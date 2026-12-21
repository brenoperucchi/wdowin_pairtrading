"""Regression tests for preventive GEX/Windows compatibility guards."""

from __future__ import annotations

import datetime as dt
import os
import sys
import types
from pathlib import Path

import pytest

try:
    import MetaTrader5  # noqa: F401
except ImportError:
    sys.modules.setdefault("MetaTrader5", types.ModuleType("MetaTrader5"))

from gex.engine import main_dol, profit_exporter, scheduled_runner


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_update_magic_wall_manual_allows_missing_max_min_gamma(monkeypatch, tmp_path):
    nts_src = (REPO_ROOT / "gex" / "docs" / "MagicWallManual.nts").read_text(encoding="utf-8")
    assert "if GammaMax > 0 then begin" in nts_src
    assert "if GammaMin > 0 then begin" in nts_src

    tmp_engine = tmp_path / "gex" / "engine" / "profit_exporter.py"
    tmp_manual = tmp_path / "gex" / "docs" / "MagicWallManual.nts"
    tmp_engine.parent.mkdir(parents=True, exist_ok=True)
    tmp_manual.parent.mkdir(parents=True, exist_ok=True)
    tmp_manual.write_text(nts_src, encoding="utf-8")

    orig_exists = os.path.exists
    monkeypatch.setattr(profit_exporter, "__file__", str(tmp_engine))
    monkeypatch.setattr(
        os.path,
        "exists",
        lambda p: False if "Nelogica" in str(p) else orig_exists(p),
    )

    walls = [
        {"type": "MinGamma", "price": 162500.0},
        {"type": "GammaFlip", "price": 173250.5, "factor": 1.019123},
    ]
    profit_exporter.update_magic_wall_manual(walls)

    updated = tmp_manual.read_text(encoding="utf-8")
    assert "GammaMax(0.0);" in updated
    assert "GammaMin(162500.0);" in updated
    assert "GammaFlip(173250.5);" in updated
    assert "FatorConversao(1.019123);" in updated


def _utc_ts(day: int, hour: int, minute: int) -> int:
    return int(dt.datetime(2026, 12, day, hour, minute, tzinfo=dt.timezone.utc).timestamp())


def test_main_dol_strict_expected_date_raises_stale_and_preserves_extra_symbols(monkeypatch):
    expected = dt.date(2026, 12, 18)
    stale_bar = (_utc_ts(17, 16, 55), 0.0, 0.0, 0.0, 5783.0)
    fresh_wdo = (_utc_ts(18, 16, 55), 0.0, 0.0, 0.0, 5550.5)
    fresh_front = (_utc_ts(18, 16, 55), 0.0, 0.0, 0.0, 5562.0)

    bars_by_symbol = {"WDOG27": [stale_bar]}
    queried = []

    fake_mt5 = types.SimpleNamespace(
        TIMEFRAME_M5=5,
        TIMEFRAME_D1=16408,
        symbol_select=lambda sym, flag: True,
        copy_rates_from_pos=lambda sym, tf, start, count: (
            queried.append((sym, tf)) or (bars_by_symbol.get(sym) if tf == 5 else None)
        ),
        symbol_info_tick=lambda sym: None,
        shutdown=lambda: None,
    )

    monkeypatch.setattr(main_dol, "mt5", fake_mt5)
    monkeypatch.setattr(main_dol, "init_mt5_robust", lambda *a, **kw: True)
    monkeypatch.setattr(main_dol, "_detect_active_wdo", lambda ref_date=None: "WDOG27")
    monkeypatch.setattr(main_dol, "_get_expected_trading_day", lambda: expected)
    monkeypatch.setattr(main_dol.time, "sleep", lambda *_: None)

    with pytest.raises(main_dol.StaleMarketData):
        main_dol.get_wdo_price(
            ref_date=dt.date(2026, 12, 21),
            extra_symbols=["WDOF27", "WDOZ26"],
            strict_expected_date=True,
        )

    queried.clear()
    bars_by_symbol["WDOG27"] = [stale_bar, fresh_wdo]
    bars_by_symbol["WDOF27"] = [fresh_front]
    bars_by_symbol["WDOZ26"] = [fresh_front]

    price, active_sym, contract_prices = main_dol.get_wdo_price(
        ref_date=dt.date(2026, 12, 21),
        extra_symbols=["WDOF27", "WDOZ26"],
        strict_expected_date=True,
    )
    assert active_sym == "WDOG27"
    assert price == 5550.5
    assert contract_prices == {"WDOG27": 5550.5, "WDOF27": 5562.0}
    assert all(sym != "WDOZ26" for sym, _ in queried)


def test_scheduled_runner_retries_exit_code_3_and_succeeds(monkeypatch):
    class _FakeDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2026, 12, 21, 7, 35, 0)

    results = [
        types.SimpleNamespace(returncode=3),
        types.SimpleNamespace(returncode=0),
    ]
    calls = []
    sleeps = []

    def fake_run(cmd, cwd=None, env=None, timeout=None):
        calls.append(cmd)
        return results.pop(0)

    monkeypatch.setattr(scheduled_runner, "datetime", _FakeDateTime)
    monkeypatch.setattr(scheduled_runner.subprocess, "run", fake_run)
    monkeypatch.setattr(scheduled_runner.time, "sleep", lambda sec: sleeps.append(sec))

    rc = scheduled_runner.run_pipeline_step(
        "[2/14] Dólar Futuro / WDO (B3)",
        "gex.engine.main_dol",
        retry_on_codes=(3,),
    )
    assert rc == 0
    assert len(calls) == 2
    assert sleeps == [300]
