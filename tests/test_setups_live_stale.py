"""Regressão de 01/12/2026: com o WDO$N parado após a rolagem, cada requisição repetia 3 tentativas com espera de 2 s
sob o lock global do setups_live e o servidor enfileirava todas as rotas (12 a 40 s). Agora a falha fica em cache,
a série contínua parada cai para o contrato vigente e o lock não é segurado em esperas repetidas."""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from core import setups_live as sl


def _rates(*times):
    arr = np.zeros(len(times), dtype=[("time", "<i8"), ("open", "<f8"), ("high", "<f8"), ("low", "<f8"),
                                       ("close", "<f8"), ("tick_volume", "<u8"), ("real_volume", "<u8")])
    for i, t in enumerate(times):
        arr[i]["time"] = int(pd.Timestamp(t).timestamp())
        arr[i]["open"] = arr[i]["high"] = arr[i]["low"] = arr[i]["close"] = 1.0
    return arr


class _Lock:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeMT5:
    def __init__(self, series):
        self.series = series          # {simbolo: array}
        self.calls = []
        self.selected = []

    def symbol_select(self, sym, on):
        self.selected.append(sym)
        return True

    def copy_rates_range(self, sym, tf, start, end):
        self.calls.append(sym)
        return self.series.get(sym)


@pytest.fixture(autouse=True)
def _reset():
    sl._fail.update(t=-2 * sl._FAIL_MEMORY_SEC, msg="")
    sl._cache.clear()
    yield
    sl._fail.update(t=-2 * sl._FAIL_MEMORY_SEC, msg="")
    sl._cache.clear()


def test_stale_continuous_falls_back_to_front_contract(monkeypatch):
    now = datetime(2026, 12, 1, 9, 25, 30)
    mt5 = _FakeMT5({"WDO$N": _rates("2026-11-30 18:25"), "WDOF27": _rates("2026-12-01 09:20", "2026-12-01 09:25")})
    monkeypatch.setattr(sl, "_front_symbol", lambda sym, d: "WDOF27" if sym.startswith("WDO") else None)
    raw0 = mt5.copy_rates_range("WDO$N", 5, None, None)
    raw = sl._prefer_front_contract(mt5, _Lock(), "WDO$N", 5, datetime(2026, 12, 1), now, raw0)
    assert pd.Timestamp(raw[-1]["time"], unit="s") == pd.Timestamp("2026-12-01 09:25")
    assert "WDOF27" in mt5.selected


def test_fresh_continuous_is_left_alone(monkeypatch):
    now = datetime(2026, 12, 1, 9, 25, 30)
    mt5 = _FakeMT5({"WIN$N": _rates("2026-12-01 09:25"), "WINZ26": _rates("2026-12-01 09:25")})
    monkeypatch.setattr(sl, "_front_symbol", lambda sym, d: "WINZ26")
    raw0 = mt5.copy_rates_range("WIN$N", 5, None, None)
    out = sl._prefer_front_contract(mt5, _Lock(), "WIN$N", 5, datetime(2026, 12, 1), now, raw0)
    assert out is raw0
    assert mt5.calls == ["WIN$N"]            # nenhuma consulta extra ao contrato vigente


def test_outside_session_does_not_query_front_contract(monkeypatch):
    now = datetime(2026, 12, 1, 7, 30)
    mt5 = _FakeMT5({"WDO$N": _rates("2026-11-30 18:25")})
    monkeypatch.setattr(sl, "_front_symbol", lambda sym, d: "WDOF27")
    raw0 = mt5.copy_rates_range("WDO$N", 5, None, None)
    assert sl._prefer_front_contract(mt5, _Lock(), "WDO$N", 5, datetime(2026, 12, 1), now, raw0) is raw0
    assert mt5.calls == ["WDO$N"]


def test_repeated_failure_is_cached_and_does_not_sleep(monkeypatch):
    calls = {"fetch": 0, "sleep": 0}

    def fake_fetch(now):
        calls["fetch"] += 1
        return {}, {"WIN$N_M5": pd.Timestamp("2026-12-01 09:20"), "WDO$N_M5": pd.Timestamp("2026-11-30 18:25")}

    import time as real_time
    monkeypatch.setattr(sl, "_fetch_mt5_extension", fake_fetch)
    monkeypatch.setattr(real_time, "sleep", lambda s: calls.__setitem__("sleep", calls["sleep"] + 1))
    monkeypatch.setattr(sl, "_get_csv_end", lambda: "2026-11-11")
    now = datetime(2026, 12, 1, 9, 25, 30)

    with pytest.raises(RuntimeError, match="barras incompletas"):
        sl.trades_for("2026-12-01", "WIN", True, now=now)
    first_fetch, first_sleep = calls["fetch"], calls["sleep"]
    assert first_fetch == 3 and first_sleep == 2        # primeira falha: 3 tentativas, como antes

    for asset in ("WDO", "WIN", "WDO"):                 # as demais requisições do minuto não reconsultam o MT5
        with pytest.raises(RuntimeError, match="falha recente"):
            sl.trades_for("2026-12-01", asset, True, now=now)
    assert calls["fetch"] == first_fetch
    assert calls["sleep"] == first_sleep


def test_after_ttl_retries_once_without_sleep(monkeypatch):
    calls = {"fetch": 0, "sleep": 0}

    def fake_fetch(now):
        calls["fetch"] += 1
        return {}, {"WIN$N_M5": pd.Timestamp("2026-12-01 09:20"), "WDO$N_M5": pd.Timestamp("2026-11-30 18:25")}

    import time as real_time
    monkeypatch.setattr(sl, "_fetch_mt5_extension", fake_fetch)
    monkeypatch.setattr(real_time, "sleep", lambda s: calls.__setitem__("sleep", calls["sleep"] + 1))
    monkeypatch.setattr(sl, "_get_csv_end", lambda: "2026-11-11")
    now = datetime(2026, 12, 1, 9, 25, 30)
    with pytest.raises(RuntimeError):
        sl.trades_for("2026-12-01", "WIN", True, now=now)
    # envelhece a falha para além do TTL (mas dentro da memória de 15 min)
    sl._fail["t"] = float(sl._fail["t"]) - (sl._FAIL_TTL_SEC + 1)
    calls.update(fetch=0, sleep=0)
    with pytest.raises(RuntimeError, match="barras incompletas"):
        sl.trades_for("2026-12-01", "WIN", True, now=now)
    assert calls["fetch"] == 1 and calls["sleep"] == 0
