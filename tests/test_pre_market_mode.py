# -*- coding: utf-8 -*-
"""Testes do Modo Pré-Mercado (08:30–09:00 · Estilo 2)."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from core.gex_live_dealer_engine import GexLiveDealerEngine
from core.profit_mt5_flow_engine import (
    BRT_TZ,
    ProfitMt5FlowEngine,
    SymbolMicrostructureState,
    _has_walls_for_date,
    _is_pre_market_window,
)


def _sample_d1_bars(n: int = 18, base_px: float = 163800.0, step: float = 50.0):
    bars = []
    base_ts = int(datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc).timestamp())
    for i in range(n):
        c = base_px + (i % 5 - 2) * step
        o = c - step * 0.4
        bars.append({
            "time": base_ts + i * 300,
            "timestamp": base_ts + i * 300,
            "open": o,
            "high": max(o, c) + step * 0.5,
            "low": min(o, c) - step * 0.5,
            "close": c,
            "volume": 1000.0 + i * 10,
            "buy_vol": 550.0 + i * 5,
            "sell_vol": 450.0 + i * 5,
            "delta_bar": 100.0,
            "inst_delta_bar": 40.0 if i % 2 == 0 else -30.0,
            "ret_delta_bar": -10.0,
            "buy_deals": 100,
            "sell_deals": 90,
            "cvd": (i + 1) * 100.0,
            "cvd_total": (i + 1) * 100.0,
            "cvd_inst": (i + 1) * 20.0,
            "cvd_retail": (i + 1) * -10.0,
            "is_prev_day": True,
        })
    return bars


def test_is_pre_market_window_boundaries():
    # Terça-feira (2026-12-15)
    assert _is_pre_market_window(datetime(2026, 12, 15, 8, 29, tzinfo=BRT_TZ)) is False
    assert _is_pre_market_window(datetime(2026, 12, 15, 8, 30, tzinfo=BRT_TZ)) is True
    assert _is_pre_market_window(datetime(2026, 12, 15, 8, 55, tzinfo=BRT_TZ)) is True
    assert _is_pre_market_window(datetime(2026, 12, 15, 9, 14, tzinfo=BRT_TZ)) is True
    assert _is_pre_market_window(datetime(2026, 12, 15, 9, 15, tzinfo=BRT_TZ)) is False
    # Fim de semana (sábado e domingo)
    assert _is_pre_market_window(datetime(2026, 12, 12, 8, 45, tzinfo=BRT_TZ)) is False
    assert _is_pre_market_window(datetime(2026, 12, 13, 8, 45, tzinfo=BRT_TZ)) is False
    # Conversão de fuso UTC -> BRT (11:45 UTC = 08:45 BRT)
    assert _is_pre_market_window(datetime(2026, 12, 15, 11, 45, tzinfo=timezone.utc)) is True


def test_has_walls_for_date():
    import os
    daily_csv = os.path.join("mt5", "Files", "magicwalls_gex_win_daily.csv")
    latest_date = None
    with open(daily_csv, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s or "session_date" in s:
                continue
            latest_date = s.split(";")[0].strip()
            break
    assert latest_date
    assert _has_walls_for_date(latest_date) is True
    assert _has_walls_for_date("2099-01-01") is False


def test_summary_payload_uses_ref_price_without_mutating_state():
    st = SymbolMicrostructureState(asset="WIN", inst_lot_threshold=50, mid_lot_threshold=10, tick_size=5.0, wall_zone_radius=60.0)
    st.reset_session("2026-12-15")
    st.walls = [
        {"type": "Wall", "price": 163000.0, "width": 2, "label": "Wall", "color": "#fff", "style": "solid"},
        {"type": "GammaFlip", "price": 163800.0, "width": 2, "label": "Flip", "color": "#ff0", "style": "solid"},
        {"type": "Wall", "price": 164500.0, "width": 2, "label": "Wall", "color": "#fff", "style": "solid"},
    ]
    st._init_wall_stats()
    assert st.last_price == 0.0

    payload = st.get_summary_payload(ref_price=163900.0)
    assert st.last_price == 0.0
    assert payload["last_price"] == 163900.0
    assert payload["vwap"] == 0.0
    assert len(payload["walls_radar"]["support_walls"]) >= 1
    assert len(payload["walls_radar"]["resistance_walls"]) >= 1
    assert payload["walls_radar"]["support_walls"][0]["price"] == 163800.0
    assert payload["walls_radar"]["resistance_walls"][0]["price"] == 164500.0


def test_dealer_engine_returns_zero_signals_when_only_prev_day_bars():
    engine = GexLiveDealerEngine()
    d1_bars = _sample_d1_bars(18, base_px=163800.0, step=50.0)
    walls = [
        {"type": "Wall", "price": 163500.0, "width": 2, "gex": -2e8},
        {"type": "GammaFlip", "price": 163800.0, "width": 2, "gex": 0.0},
        {"type": "Wall", "price": 164200.0, "width": 2, "gex": 3e8},
    ]
    res = engine._evaluate_intraday_signals_and_scorecard(
        asset="WIN",
        m5_series=d1_bars,
        model=engine.win_model,
        all_walls=walls,
        sess_date="2026-12-15",
        is_live_session=True,
    )
    assert res["signals_log"] == []
    assert len(res["m5_enriched_series"]) == len(d1_bars)
    assert all("smart_swing_wave" in bar for bar in res["m5_enriched_series"])


def test_flow_engine_update_activates_pre_market_at_0845_brt():
    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is not None:
                return datetime(2026, 12, 15, 8, 45, 0, tzinfo=BRT_TZ).astimezone(tz)
            return datetime(2026, 12, 15, 8, 45, 0)

    engine = ProfitMt5FlowEngine()
    fake_prev = {
        "ok": True,
        "is_historical": True,
        "selected_date": "2026-12-14",
        "WIN": {
            "active_contract": "WINZ26",
            "last_price": 163940.0,
            "m5_cvd_series": _sample_d1_bars(24, base_px=163800.0, step=50.0),
        },
        "WDO": {
            "active_contract": "WDOF27",
            "last_price": 5787.5,
            "m5_cvd_series": _sample_d1_bars(24, base_px=5785.0, step=1.5),
        },
    }

    with patch("core.profit_mt5_flow_engine.datetime", _FakeDateTime), \
         patch("core.profit_mt5_flow_engine._has_walls_for_date", return_value=True), \
         patch.object(engine, "_poll_mt5_ticks"), \
         patch.object(engine, "_poll_profit_rtd_folder"), \
         patch.object(engine, "_detect_mt5_contracts"), \
         patch.object(engine, "_get_latest_non_empty_prev_session", return_value=fake_prev), \
         patch.object(engine, "_resolve_prev_close", side_effect=lambda sym, dt, c="": 163940.0 if sym == "WIN" else 5787.5), \
         patch("core.options_live_radar_engine.options_radar_singleton.update", return_value={"ok": False}):
        snap = engine.update(force=True)

    assert snap["ok"] is True
    assert snap["is_pre_market"] is True
    assert snap["is_historical"] is False
    assert snap["selected_date"] == "2026-12-15"
    for sym in ("WIN", "WDO"):
        asset_p = snap[sym]
        assert asset_p["is_pre_market"] is True
        assert asset_p["volume_profile"] is None
        assert asset_p["vwap"] == 0.0
        assert len(asset_p["m5_cvd_series"]) == 18
        assert all(bar.get("is_prev_day") is True for bar in asset_p["m5_cvd_series"])
        assert asset_p["walls_radar"]["support_walls"] or asset_p["walls_radar"]["resistance_walls"]
        assert "error" not in asset_p["caminho_a"]
        enriched_series = asset_p["caminho_a"]["m5_dealer_vs_flow_series"]
        assert len(enriched_series) == 18
        assert all(bar.get("is_prev_day") is True and "smart_swing_wave" in bar for bar in enriched_series)
        assert asset_p["caminho_a"]["signals_log"] == []


def test_flow_engine_per_asset_pre_market_when_wdo_opens_before_win():
    import numpy as np

    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is not None:
                return datetime(2026, 12, 16, 9, 2, 0, tzinfo=BRT_TZ).astimezone(tz)
            return datetime(2026, 12, 16, 9, 2, 0)

    engine = ProfitMt5FlowEngine()
    fake_prev = {
        "ok": True,
        "is_historical": True,
        "selected_date": "2026-12-15",
        "WIN": {
            "active_contract": "WINZ26",
            "last_price": 162750.0,
            "m5_cvd_series": _sample_d1_bars(24, base_px=162700.0, step=25.0),
        },
        "WDO": {
            "active_contract": "WDOF27",
            "last_price": 5797.0,
            "m5_cvd_series": _sample_d1_bars(24, base_px=5795.0, step=1.5),
        },
    }

    def _mock_poll_ticks(today_iso=None):
        engine.win_state.active_contract = "WING27"
        engine.wdo_state.active_contract = "WDOF27"
        t0 = int(datetime(2026, 12, 16, 9, 0, 10, tzinfo=timezone.utc).timestamp())
        engine.wdo_state.ingest_batch_vectorized(
            np.array([t0], dtype=np.int64),
            np.array([5803.5], dtype=np.float64),
            np.array([30.0], dtype=np.float64),
            np.array([1], dtype=np.int8),
        )

    with patch("core.profit_mt5_flow_engine.datetime", _FakeDateTime), \
         patch.object(engine, "_poll_mt5_ticks", side_effect=_mock_poll_ticks), \
         patch.object(engine, "_poll_profit_rtd_folder"), \
         patch.object(engine, "_detect_mt5_contracts"), \
         patch.object(engine, "_get_latest_non_empty_prev_session", return_value=fake_prev), \
         patch.object(engine, "_resolve_prev_close", side_effect=lambda sym, dt, c="": 165720.0 if sym == "WIN" else 5797.0), \
         patch("core.options_live_radar_engine.options_radar_singleton.update", return_value={"ok": False}):
        snap = engine.update(force=True)

    assert snap["ok"] is True
    assert snap["is_pre_market"] is False
    assert snap["selected_date"] == "2026-12-16"

    win_p = snap["WIN"]
    assert win_p["is_pre_market"] is True
    assert win_p["active_contract"] == "WING27"
    assert len(win_p["m5_cvd_series"]) == 18
    assert all(bar.get("is_prev_day") is True for bar in win_p["m5_cvd_series"])
    assert win_p["walls_radar"]["support_walls"] or win_p["walls_radar"]["resistance_walls"]

    wdo_p = snap["WDO"]
    assert wdo_p["is_pre_market"] is False
    assert wdo_p["active_contract"] == "WDOF27"
    assert len(wdo_p["m5_cvd_series"]) == 19
    assert sum(1 for bar in wdo_p["m5_cvd_series"] if bar.get("is_prev_day")) == 18
    assert sum(1 for bar in wdo_p["m5_cvd_series"] if not bar.get("is_prev_day")) == 1
    assert wdo_p["m5_cvd_series"][-1]["close"] == 5803.5


def test_prev_day_warmup_shifts_rollover_carry_when_contract_changes():
    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is not None:
                return datetime(2026, 12, 16, 8, 45, 0, tzinfo=BRT_TZ).astimezone(tz)
            return datetime(2026, 12, 16, 8, 45, 0)

    engine = ProfitMt5FlowEngine()
    d1_win = _sample_d1_bars(24, base_px=162700.0, step=25.0)
    raw_last_close = d1_win[-1]["close"]
    fake_prev = {
        "ok": True,
        "is_historical": True,
        "selected_date": "2026-12-15",
        "WIN": {
            "active_contract": "WINZ26",
            "last_price": raw_last_close,
            "m5_cvd_series": d1_win,
        },
        "WDO": {
            "active_contract": "WDOF27",
            "last_price": 5797.0,
            "m5_cvd_series": _sample_d1_bars(24, base_px=5795.0, step=1.5),
        },
    }

    def _mock_contracts(force_refresh=False):
        engine.win_state.active_contract = "WING27"
        engine.wdo_state.active_contract = "WDOF27"

    with patch("core.profit_mt5_flow_engine.datetime", _FakeDateTime), \
         patch("core.profit_mt5_flow_engine._has_walls_for_date", return_value=True), \
         patch.object(engine, "_poll_mt5_ticks"), \
         patch.object(engine, "_poll_profit_rtd_folder"), \
         patch.object(engine, "_detect_mt5_contracts", side_effect=_mock_contracts), \
         patch.object(engine, "_get_latest_non_empty_prev_session", return_value=fake_prev), \
         patch.object(engine, "_resolve_prev_close", side_effect=lambda sym, dt, c="": 165720.0 if sym == "WIN" else 5797.0), \
         patch("core.options_live_radar_engine.options_radar_singleton.update", return_value={"ok": False}):
        snap = engine.update(force=True)

    win_warmup = snap["WIN"]["m5_cvd_series"]
    assert len(win_warmup) == 18
    assert win_warmup[-1]["close"] == 165720.0
    assert all(165000.0 <= bar["close"] <= 166500.0 for bar in win_warmup)
    assert snap["WIN"]["walls_radar"]["support_walls"] or snap["WIN"]["walls_radar"]["resistance_walls"]
