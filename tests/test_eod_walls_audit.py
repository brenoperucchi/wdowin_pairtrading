# -*- coding: utf-8 -*-
"""Testes do motor causal de auditoria EOD das MagicWalls (core/eod_walls_audit.py)."""
import math
import os
import json

from core.eod_walls_audit import CACHE_PATH, get_eod_walls_audit


def test_eod_walls_audit_schema_and_bounds():
    data = get_eod_walls_audit(max_age_hours=24.0)
    assert data.get("ok") is True
    assert os.path.exists(CACHE_PATH)

    assets = data.get("assets", {})
    for sym, lo_hw, hi_hw in (("WIN", 120.0, 420.0), ("WDO", 3.0, 12.0)):
        a = assets.get(sym, {})
        assert a.get("ok") is True, f"{sym} falhou: {a}"

        hw = float(a["adaptive_half_width_pts"])
        assert lo_hw <= hw <= hi_hw
        assert not math.isnan(hw)

        t20 = a["last20_touches"]
        assert 1 <= t20["total"] <= 20
        assert t20["hold_cnt"] + t20["break_cnt"] == t20["total"]
        assert 0.0 <= t20["hold_pct"] <= 100.0

        w1_20 = a["last20_touches_w1"]
        assert 1 <= w1_20["total"] <= 20
        assert w1_20["hold_cnt"] + w1_20["break_cnt"] == w1_20["total"]
        assert 0.0 <= w1_20["hold_pct"] <= 100.0
        assert isinstance(a["w1_fallback_active"], bool)

        curr_gex = a.get("current_walls_gex", [])
        assert len(curr_gex) > 0
        assert any(float(x.get("abs_gex", 0.0)) > 0.0 for x in curr_gex)
        assert len(a.get("walls_gex_by_date", {})) > 0

        strip = a["daily_strip_20d"]
        assert len(strip) == 20
        dates = [row["date"] for row in strip]
        assert dates == sorted(dates)
        for row in strip:
            assert row["range_pct"] >= 0.0
            assert row["hold_cnt"] >= 0 and row["break_cnt"] >= 0

    with open(CACHE_PATH, "r", encoding="utf-8") as f:
        disk = json.load(f)
    assert disk.get("ok") is True
