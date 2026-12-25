from __future__ import annotations

import glob
import os
from datetime import date, datetime
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from core.mt5_client import is_continuous_pointing_to_expired, is_mt5_symbol_expired
from core.profit_statarb_engine import build_rollover_adjusted_closes
from gex.engine import cboe_fetcher, main_dol
from gex.engine.mt5_prices import get_b3_expected_win_contract, get_b3_wdo_expiry_date, get_b3_win_expiry_date


def _read_chr(path: str) -> str:
    raw = open(path, "rb").read()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="ignore")
    return raw.decode("utf-8", errors="ignore")


def test_b3_win_contract_rollover_calendar():
    assert get_b3_expected_win_contract(date(2026, 12, 15)) == ("WINZ26", None, date(2026, 12, 16))
    assert get_b3_expected_win_contract(date(2026, 12, 16)) == ("WING27", "WINZ26", date(2027, 2, 17))


def test_build_rollover_adjusted_closes_preserves_market_gap_and_anchors():
    roll_ts = int((datetime(2026, 12, 16, 0, 0, 0) - datetime(1970, 1, 1)).total_seconds())
    times = np.array(
        [
            roll_ts - 600,
            roll_ts - 300,
            roll_ts + 9 * 3600,
            roll_ts + 9 * 3600 + 300,
        ],
        dtype=np.int64,
    )
    # D-1 close = 162750, carry gap = +3035, market overnight gap = -450 -> D0 open = 162750 + 3035 - 450 = 165335
    closes = np.array([162700.0, 162750.0, 165335.0, 165400.0], dtype=np.float64)
    events = [(roll_ts, 3035.0)]

    adj_stat = build_rollover_adjusted_closes(closes, times, "WINFUT", anchor_to_latest=False, events=events)
    assert np.allclose(adj_stat[:2], [162700.0, 162750.0])
    assert np.allclose(adj_stat[2:], [162300.0, 162365.0])
    # Real market gap (-450 pts) between D-1 close and D0 open is preserved
    assert adj_stat[2] - adj_stat[1] == -450.0
    # Input array is not mutated
    assert closes[2] == 165335.0

    adj_nwe = build_rollover_adjusted_closes(closes, times, "WINFUT", anchor_to_latest=True, events=events)
    assert np.allclose(adj_nwe[:2], [165735.0, 165785.0])
    assert np.allclose(adj_nwe[2:], [165335.0, 165400.0])
    assert adj_nwe[2] - adj_nwe[1] == -450.0


def test_magicwalls_10_profile_charts_rolled_from_winz26():
    expected_win, expiring_win, _ = get_b3_expected_win_contract(date(2026, 12, 16))
    prof_dir = os.path.join("mt5", "Profiles", "Charts", "MagicWalls_10")
    chr_files = sorted(glob.glob(os.path.join(prof_dir, "*.chr")))
    if not chr_files:
        pytest.skip("perfil MagicWalls_10 não está no repositório")
    assert len(chr_files) >= 8

    win_symbols = []
    for fp in chr_files:
        txt = _read_chr(fp)
        for line in txt.splitlines():
            if line.startswith("symbol="):
                sym = line.split("=", 1)[1].strip()
                assert sym != expiring_win
                if sym.startswith("WIN"):
                    win_symbols.append(sym)
                break

    assert len(win_symbols) >= 8
    assert all(sym == expected_win for sym in win_symbols)


def test_is_mt5_symbol_expired_win_and_wdo_boundaries():
    # WINZ26 vence em 2026-12-16; em 2026-12-17 ja esta vencido e WING27 segue ativo
    assert get_b3_win_expiry_date(2026, 12) == date(2026, 12, 16)
    assert is_mt5_symbol_expired("WINZ26", ref_date=date(2026, 12, 15)) is False
    assert is_mt5_symbol_expired("WINZ26", ref_date=date(2026, 12, 16)) is False
    assert is_mt5_symbol_expired("WINZ26", ref_date=date(2026, 12, 17)) is True
    assert is_mt5_symbol_expired("WING27", ref_date=date(2026, 12, 17)) is False

    # Proxima rolagem WIN: fev/2027 (2027-02-17)
    feb_exp = get_b3_win_expiry_date(2027, 2)
    assert feb_exp == date(2027, 2, 17)
    assert is_mt5_symbol_expired("WING27", ref_date=date(2027, 2, 16)) is False
    assert is_mt5_symbol_expired("WING27", ref_date=date(2027, 2, 17)) is False
    assert is_mt5_symbol_expired("WING27", ref_date=date(2027, 2, 18)) is True
    assert is_mt5_symbol_expired("WINJ27", ref_date=date(2027, 2, 18)) is False

    # WDOZ26 vence no 1o dia util de dez/2026 (2026-12-01); WDOF27 vence em 2027-01-04
    assert get_b3_wdo_expiry_date(2026, 12) == date(2026, 12, 1)
    assert is_mt5_symbol_expired("WDOZ26", ref_date=date(2026, 12, 1)) is False
    assert is_mt5_symbol_expired("WDOZ26", ref_date=date(2026, 12, 17)) is True

    assert get_b3_wdo_expiry_date(2027, 1) == date(2027, 1, 4)
    assert is_mt5_symbol_expired("WDOF27", ref_date=date(2026, 12, 17)) is False
    # Na rolagem de 2026-12-30, WDOF27 ainda nao venceu e segue disponivel para carry
    assert is_mt5_symbol_expired("WDOF27", ref_date=date(2026, 12, 30)) is False
    assert is_mt5_symbol_expired("WDOF27", ref_date=date(2027, 1, 4)) is False
    assert is_mt5_symbol_expired("WDOF27", ref_date=date(2027, 1, 5)) is True


def test_is_continuous_pointing_to_expired(monkeypatch):
    from core.mt5_client import mt5  # o mesmo módulo que a função usa, mesmo se outro teste trocou o MetaTrader5

    desc_holder = {"desc": "IBOVESPA MINI - Por Liquidez (WINZ26) - Sem Ajustes"}
    monkeypatch.setattr(mt5, "terminal_info", lambda: SimpleNamespace(name="MetaTrader 5"), raising=False)
    monkeypatch.setattr(
        mt5,
        "symbol_info",
        lambda sym: SimpleNamespace(description=desc_holder["desc"], basis="") if sym == "WIN$N" else None,
        raising=False,
    )

    assert is_continuous_pointing_to_expired("WIN$N", ref_date=date(2026, 12, 17)) is True

    desc_holder["desc"] = "IBOVESPA MINI - Por Liquidez (WING27) - Sem Ajustes"
    assert is_continuous_pointing_to_expired("WIN$N", ref_date=date(2026, 12, 17)) is False


def test_cboe_fetcher_falls_back_to_yfinance_on_stale_snapshot(monkeypatch):
    monkeypatch.setattr(cboe_fetcher, "_PAYLOAD_CACHE", {})
    stale_payload = {
        "timestamp": "2026-11-23 11:11:18",
        "data": {"current_price": 101.21, "options": []},
    }
    monkeypatch.setattr(cboe_fetcher, "_download_cboe_json", lambda ticker, url: stale_payload)
    monkeypatch.setattr(cboe_fetcher, "archive_payload", lambda *args, **kwargs: None)

    fake_df = pd.DataFrame([{"ticker": "FXE_TEST", "strike": 98.0, "oi": 500.0}])
    expected_ref = "2026-12-18 (Multi-Exp YF: 4 vencs, Top OI: 2026-12-18)"
    monkeypatch.setattr(
        cboe_fetcher,
        "_fetch_yfinance_chain",
        lambda ticker, **kwargs: (98.46, fake_df, expected_ref),
    )

    spot, df, ref_str = cboe_fetcher.fetch_cboe_chain("FXE", max_dte=120)
    assert spot == 98.46
    assert ref_str == expected_ref
    assert len(df) == 1


def test_main_dol_queries_only_active_and_explicit_extra_symbols(monkeypatch):
    queried = []

    monkeypatch.setattr(main_dol, "init_mt5_robust", lambda *args, **kwargs: True)
    monkeypatch.setattr(main_dol.mt5, "shutdown", lambda: None)
    monkeypatch.setattr(
        main_dol.mt5,
        "symbols_get",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not enumerate all WDO*")),
    )
    monkeypatch.setattr(main_dol, "_get_expected_trading_day", lambda: date(2026, 12, 16))

    def fake_synced(sym, **kwargs):
        queried.append(sym)
        return (5789.50 if sym == "WDOF27" else 5820.0), 1765904100

    monkeypatch.setattr(main_dol, "_get_synced_m5_price", fake_synced)

    # Dia normal: apenas WDOF27 consultado (ignora duplicata e WDOZ26 vencido)
    monkeypatch.setattr(main_dol, "_detect_active_wdo", lambda ref_date=None: "WDOF27")
    price, sym, prices = main_dol.get_wdo_price(ref_date=date(2026, 12, 17), extra_symbols=["WDOF27", "WDOZ26"])
    assert sym == "WDOF27"
    assert price == 5789.50
    assert queried == ["WDOF27"]
    assert prices == {"WDOF27": 5789.50}

    # Dia de rolagem (2026-12-30): ativo WDOG27 + front-month WDOF27 nao expirado
    queried.clear()
    monkeypatch.setattr(main_dol, "_detect_active_wdo", lambda ref_date=None: "WDOG27")
    price, sym, prices = main_dol.get_wdo_price(ref_date=date(2026, 12, 30), extra_symbols=["WDOF27"])
    assert sym == "WDOG27"
    assert queried == ["WDOG27", "WDOF27"]
    assert prices == {"WDOG27": 5820.0, "WDOF27": 5789.50}
