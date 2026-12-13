# -*- coding: utf-8 -*-
"""Testes do Radar de Estratégias de Opções B3 e endpoints FastAPI."""

import math
import unittest
from fastapi.testclient import TestClient

from core.b3_options_strategy_radar import (
    B3OptionsStrategyRadar,
    DEFAULT_SYMBOLS,
    bs_greeks,
    implied_vol_bs,
)


class TestB3OptionsStrategyRadar(unittest.TestCase):
    def test_black_scholes_and_iv_inversion(self):
        spot = 40.0
        strike = 40.0
        t_years = 21 / 252.0
        vol_pct = 35.0
        g_call = bs_greeks(spot, strike, t_years, vol_pct, "CE")
        g_put = bs_greeks(spot, strike, t_years, vol_pct, "PE")

        self.assertTrue(0.5 < g_call["delta"] < 0.7)
        self.assertTrue(-0.5 < g_put["delta"] < -0.3)
        self.assertGreater(g_call["gamma"], 0)
        self.assertLess(g_call["theta"], 0)
        self.assertGreater(g_call["vega"], 0)

        iv_c = implied_vol_bs(g_call["bs_price"], spot, strike, t_years, is_call=True)
        iv_p = implied_vol_bs(g_put["bs_price"], spot, strike, t_years, is_call=False)
        self.assertTrue(math.isclose(iv_c, vol_pct, abs_tol=0.15))
        self.assertTrue(math.isclose(iv_p, vol_pct, abs_tol=0.15))

    def test_analyze_petr4_and_b3sa3_live_or_mt5_eod(self):
        radar = B3OptionsStrategyRadar()
        for sym in ("PETR4", "B3SA3", "BOVA11"):
            d = radar.analyze(sym, force=True)
            self.assertTrue(d["ok"])
            self.assertEqual(d["symbol"], sym)
            self.assertGreater(d["spot"], 0)
            self.assertIn(d["data_source"], ("MT5_LIVE", "MT5_EOD", "B3_EOD_FALLBACK"))
            self.assertGreaterEqual(len(d["expiry_dates"]), 1)
            self.assertEqual(len(d["strategies"]), 12)
            self.assertGreater(len(d["oi_view"]), 0)
            self.assertEqual(d["lot"], 100)
            self.assertIn("rv20", d)
            self.assertIn("vrp", d)
            self.assertIn("iv_rank60", d)
            self.assertIn(d["asset_tier"], ("HIGH_PX", "LOW_PX"))
            self.assertEqual(len(d["validated_setups"]), 4)
            for vs in d["validated_setups"]:
                self.assertIn(vs["status"], ("ACTIVE", "WATCH", "OTHER_DTE"))
                self.assertGreaterEqual(len(vs["criteria"]), 4)
                self.assertIn("pf_oos", vs["bt_stats"])
                self.assertIn("priority_rank", vs)
                self.assertIn("symbol_rank", vs)
                self.assertIn("tp_target_debit", vs)
                self.assertIn("exit_deadline_date", vs)
                self.assertIn("max_leg_spread_pct", vs)
            if sym == "BOVA11":
                atm5 = next(vs for vs in d["validated_setups"] if vs["id"] == "BT_BULL_CALL_ATM_5DU")
                bova_crit = next(c for c in atm5["criteria"] if "BOVA11" in c["label"])
                self.assertFalse(bova_crit["ok"])
                self.assertNotEqual(atm5["status"], "ACTIVE")
            for st in d["strategies"]:
                self.assertGreaterEqual(len(st["legs"]), 1)
                for leg in st["legs"]:
                    self.assertTrue(leg["ticker"].startswith(sym[:4]))
                    self.assertGreater(leg["price"], 0)
                for gval in st["greeks"].values():
                    self.assertTrue(math.isfinite(gval))

    def test_screener_covers_all_10_liquid_symbols(self):
        radar = B3OptionsStrategyRadar()
        res = radar.run_screener(force=True)
        self.assertTrue(res["ok"])
        returned_syms = {row["symbol"] for row in res["rows"]}
        self.assertTrue(
            set(DEFAULT_SYMBOLS).issubset(returned_syms),
            f"Faltando símbolos: {set(DEFAULT_SYMBOLS) - returned_syms}, errors={res['errors']}",
        )
        self.assertIn("validated_opportunities", res)
        self.assertIn("near_opportunities", res)
        opps = res["validated_opportunities"]
        sort_keys = [(o["priority_rank"], o["symbol_rank"], o["expiry"]) for o in opps]
        self.assertEqual(sort_keys, sorted(sort_keys))

    def test_eod_fallback_mode(self):
        radar = B3OptionsStrategyRadar()
        radar.analyze("PETR4", lite=True)
        d = radar.analyze("PETR4", force=True, force_fallback=True)
        self.assertTrue(d["ok"])
        self.assertEqual(d["data_source"], "B3_EOD_FALLBACK")
        self.assertGreater(d["spot"], 0)
        self.assertEqual(len(d["strategies"]), 12)
        self.assertTrue(d["strategies"][0]["legs"][0]["ticker"].startswith("PETR"))

    def test_fastapi_endpoints(self):
        from server import app

        client = TestClient(app)
        r_an = client.get("/api/options-strategy-radar/analyze", params={"symbol": "PETR4"})
        self.assertEqual(r_an.status_code, 200)
        j_an = r_an.json()
        self.assertTrue(j_an["ok"])
        self.assertEqual(j_an["symbol"], "PETR4")
        self.assertEqual(len(j_an["strategies"]), 12)

        r_sc = client.get("/api/options-strategy-radar/screener")
        self.assertEqual(r_sc.status_code, 200)
        j_sc = r_sc.json()
        self.assertTrue(j_sc["ok"])
        self.assertGreaterEqual(len(j_sc["rows"]), 10)
        self.assertIn("validated_active_count", j_sc["rows"][0])
        self.assertIn("validated_active", j_sc["rows"][0])
        self.assertIn("validated_opportunities", j_sc)

        r_q = client.get("/api/options-strategy-radar/quotes", params={"tickers": "PETR4"})
        self.assertEqual(r_q.status_code, 200)
        j_q = r_q.json()
        self.assertTrue(j_q["ok"])
        self.assertIn("quotes", j_q)

        r_wc = client.get("/api/options-strategy-radar/win-context")
        self.assertEqual(r_wc.status_code, 200)
        j_wc = r_wc.json()
        self.assertTrue(j_wc["ok"])
        self.assertGreater(j_wc["implied_daily_range_pct"], 0)
        self.assertIn(j_wc["range_regime"], ("ALTA", "NORMAL", "COMPRIMIDA"))
        self.assertIn(j_wc["vrp_regime"], ("NEGATIVO", "POSITIVO"))
        self.assertIn("skew_pct60", j_wc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
