# -*- coding: utf-8 -*-
"""Testes locais para Frente D3 (GEX v2: G-1..G-7, calendario B3, paridade 17/12 e painel local)."""

import inspect
import json
import os
import unittest
from datetime import date

import pandas as pd
from fastapi.testclient import TestClient

import server
from gex.engine import cboe_fetcher
from gex.engine.black76 import black76_gamma, invert_iv_brentq
from gex.engine.gex_v2_calculator import (
    _g76_discounted,
    compute_wdo_gex_v2,
    compute_win_gex_v2,
    parse_ibov_and_dol_from_csv,
)
from gex.engine.mt5_prices import count_b3_business_days, get_b3_wdo_expiry_date
from gex.engine.walls_calculator import calculate_gex_profile


class TestGexV2Local(unittest.TestCase):
    def test_calendar_and_wdo_january_expiry(self):
        self.assertEqual(count_b3_business_days(date(2026, 12, 17), date(2027, 1, 13)), 15)
        self.assertEqual(count_b3_business_days(date(2026, 12, 17), date(2027, 1, 4)), 8)
        self.assertEqual(count_b3_business_days(date(2026, 12, 15), date(2027, 1, 15)), 19)
        self.assertEqual(get_b3_wdo_expiry_date(2027, 1), date(2027, 1, 4))

    def test_cboe_fetcher_yfinance_min_oi_is_100(self):
        src = inspect.getsource(cboe_fetcher)
        self.assertIn("min_oi_for_default_iv=100.0", src)
        self.assertNotIn("min_oi_for_default_iv=10.0", src)

    def test_parity_with_auditoria_2026_12_17(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        csv_17 = os.path.join(root, "gex", "data", "Posições em aberto-17-12-2026.csv")
        snap_path = r"C:\Users\ryzen\OpenBot\Shared\projetos\wdo_win_pair_trading\auditoria_2026-12-18\gex_recalc\mt5_snapshot_20261217.json"
        m5_path = r"C:\Users\ryzen\OpenBot\Shared\projetos\wdo_win_pair_trading\auditoria_2026-12-18\gex_recalc\mt5_m5_20261217.json"
        if not (os.path.exists(csv_17) and os.path.exists(snap_path)):
            self.skipTest("snapshot do MT5 de 17/12 só existe no computador do Miqueias")

        with open(snap_path, "r", encoding="utf-8") as f:
            snap = json.load(f)
        with open(m5_path, "r", encoding="utf-8") as f:
            m5 = json.load(f)

        meta = snap["ibov_opts"]
        prices = snap["prices"]
        ibov_m5 = m5["IBOV"]

        def _nearest_ibov(t_str: str) -> float:
            target_m = int(t_str[:2]) * 60 + int(t_str[3:])
            best_k = min(ibov_m5.keys(), key=lambda k: abs(int(k[:2]) * 60 + int(k[3:]) - target_m))
            return float(ibov_m5[best_k])

        opt_quotes = {}
        for tk, p in prices.items():
            m = meta.get(tk)
            if not m or not p.get("d1_close"):
                continue
            t_str = p["m5_last"]["t"] if p.get("m5_last") else "16:55"
            opt_quotes[tk] = {
                "strike": float(m["strike"]),
                "exp": m["exp"],
                "right": m["right"],
                "type": "CALL" if m["right"] == 0 else "PUT",
                "px": float(p["d1_close"]),
                "S_t": _nearest_ibov(t_str),
            }

        ibov_opts, dol_opts, oi_d, _ = parse_ibov_and_dol_from_csv(csv_17, mt5_ibov_meta=meta)
        self.assertEqual(oi_d, date(2026, 12, 17))

        win_res = compute_win_gex_v2(
            options_all=ibov_opts,
            f_win=168300.0,
            s_ibov=165257.0,
            ref_date=date(2026, 12, 17),
            r_di=0.13652,
            iv_v1=0.1448,
            option_quotes=opt_quotes,
        )
        self.assertTrue(win_res["ok"])
        self.assertEqual(win_res["v2"]["du_b3"], 15)
        self.assertTrue(win_res["v1"]["max_gamma_edge_artifact"])
        self.assertLessEqual(abs(win_res["v2"]["gamma_flip"] - 170807.0), 100.0)

        wdo_res = compute_wdo_gex_v2(
            dol_options=dol_opts,
            f_wdo=5688.0,
            ref_date=date(2026, 12, 17),
            iv_default=0.12,
            r_di=0.13652,
        )
        self.assertTrue(wdo_res["ok"])
        self.assertEqual(wdo_res["front_expiry_v2"], "2027-01-04")
        self.assertEqual(wdo_res["v2"]["du_b3"], 8)
        self.assertTrue(wdo_res["v1"]["max_gamma_edge_artifact"])
        self.assertGreaterEqual(wdo_res["v2"]["gamma_flip"], 5350.0)
        self.assertLessEqual(wdo_res["v2"]["gamma_flip"], 5395.0)
        self.assertTrue(wdo_res["iv_is_default"])

        # Motor oficial (`walls_calculator.calculate_gex_profile` + `black76.py`) deve reproduzir GEX v2
        iv_v2_used = float(win_res["v2"]["iv_pct"]) / 100.0
        g_scal = black76_gamma(165257.0 * (1.13652 ** (15 / 252.0)), 166000.0, 15 / 252.0, iv_v2_used, r=0.13652)
        g_ref = float(_g76_discounted(165257.0 * (1.13652 ** (15 / 252.0)), 166000.0, 15 / 252.0, iv_v2_used, 0.13652))
        self.assertAlmostEqual(g_scal, g_ref, places=10)
        self.assertIsNotNone(invert_iv_brentq("CALL", 1000.0, 166000.0, 166000.0, 15 / 252.0, 0.13652))

        walls_official = calculate_gex_profile(
            options_df=pd.DataFrame(ibov_opts),
            current_win=168300.0,
            current_ibov=165257.0,
            iv=iv_v2_used,
            expiry_days=15,
            r=0.13652,
            use_anchored_factor=True,
            ref_date=date(2026, 12, 17),
            engine="v2",
        )
        by_type = {w["type"]: w["price"] for w in walls_official if w["type"] in ("GammaFlip", "MaxGamma", "MinGamma")}
        self.assertAlmostEqual(by_type["GammaFlip"], win_res["v2"]["gamma_flip"], delta=5.0)
        self.assertLessEqual(abs(by_type["GammaFlip"] - 170807.0), 100.0)
        self.assertAlmostEqual(by_type["MaxGamma"], win_res["v2"]["max_gamma"], delta=5.0)
        self.assertGreater(abs(abs(by_type["MaxGamma"] / 168300.0 - 1.0) - 0.045), 0.005)
        official_widths = {w["strike_ibov"]: w["width"] for w in walls_official if w["type"] == "Wall"}
        v2_widths = {w["strike"]: w["width"] for w in win_res["v2"]["all_walls"] if w["strike"] in official_widths}
        self.assertEqual(official_widths, v2_widths)

    def test_api_gex_v2_audit_endpoint(self):
        client = TestClient(server.app)
        resp = client.get("/api/gex-v2-audit?force=1")
        if resp.status_code == 404:
            self.skipTest("sem posições em aberto da B3 em gex/data neste computador")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["local_only"])
        self.assertTrue(data["regra_5_mt5_untouched"])
        self.assertTrue(data["WIN"]["ok"])
        self.assertTrue(data["WIN"]["v2"].get("all_walls"))
        self.assertIn("width", data["WIN"]["v2"]["all_walls"][0])
        self.assertTrue(data["WDO"]["ok"])
        self.assertTrue(data["WDO"]["v2"].get("all_walls"))
        self.assertIn("width", data["WDO"]["v2"]["all_walls"][0])
        self.assertIn("global_etf_audit", data)
        self.assertEqual(data["global_etf_audit"]["yfinance_min_oi_for_default_iv"], 100)
        self.assertTrue(data["conventions"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
