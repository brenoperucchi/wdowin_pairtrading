# -*- coding: utf-8 -*-
"""Testes do Radar de Estratégias de Opções B3 e endpoints FastAPI."""

import math
import os
import tempfile
import unittest
from datetime import datetime
from fastapi.testclient import TestClient

from core.b3_options_journal import B3OptionsJournal, compute_position_mtm
from core.b3_options_strategy_radar import (
    BRT,
    CATALOG_CACHE_PATH,
    B3OptionsStrategyRadar,
    DEFAULT_SYMBOLS,
    _compute_book_audit,
    bs_greeks,
    implied_vol_bs,
)


def _has_live_mt5_or_catalog_cache() -> bool:
    """True quando existe cache local do catálogo B3 ou MetaTrader5 real (não stub de CI)."""
    if os.path.isfile(CATALOG_CACHE_PATH):
        return True
    try:
        import MetaTrader5 as _mt5

        return getattr(_mt5, "__file__", None) is not None
    except ImportError:
        return False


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

    @unittest.skipUnless(
        _has_live_mt5_or_catalog_cache(),
        "Requer MetaTrader5 real ou cache local data/b3_options_catalog_cache.json",
    )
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
            self.assertIn("option_chain", d)
            self.assertGreater(len(d["option_chain"]), 0)
            chain_legs = [row.get("ce") or row.get("pe") for row in d["option_chain"] if row.get("ce") or row.get("pe")]
            self.assertGreater(len(chain_legs), 0)
            self.assertIn("ticker", chain_legs[0])
            self.assertIn("delta", chain_legs[0])
            self.assertIn("iv", chain_legs[0])
            self.assertIn("mid", chain_legs[0])
            self.assertEqual(d["lot"], 100)
            self.assertIn("rv20", d)
            self.assertIn("vrp", d)
            self.assertIn("iv_rank60", d)
            self.assertIn(d["asset_tier"], ("HIGH_PX", "LOW_PX"))
            self.assertEqual(len(d["validated_setups"]), 5)
            otm = next(vs for vs in d["validated_setups"] if vs["id"] == "BT_BULL_CALL_OTM_15_35DU")
            if otm["legs"]:
                self.assertGreater(otm["tp_target_debit"], otm["debit"])
                self.assertLess(otm["sl_target_debit"], otm["debit"])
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

    @unittest.skipUnless(
        _has_live_mt5_or_catalog_cache(),
        "Requer MetaTrader5 real ou cache local data/b3_options_catalog_cache.json",
    )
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

    @unittest.skipUnless(
        _has_live_mt5_or_catalog_cache(),
        "Requer MetaTrader5 real ou cache local data/b3_options_catalog_cache.json",
    )
    def test_eod_fallback_mode(self):
        radar = B3OptionsStrategyRadar()
        radar.analyze("PETR4", lite=True)
        d = radar.analyze("PETR4", force=True, force_fallback=True)
        self.assertTrue(d["ok"])
        self.assertEqual(d["data_source"], "B3_EOD_FALLBACK")
        self.assertGreater(d["spot"], 0)
        self.assertEqual(len(d["strategies"]), 12)
        self.assertTrue(d["strategies"][0]["legs"][0]["ticker"].startswith("PETR"))

    def test_fastapi_journal_and_equity_curves_endpoints(self):
        from server import app

        client = TestClient(app)

        r_jn = client.get("/api/options-strategy-radar/journal", params={"refresh": 0})
        self.assertEqual(r_jn.status_code, 200)
        j_jn = r_jn.json()
        self.assertTrue(j_jn["ok"])
        self.assertIn("open", j_jn)
        self.assertIn("closed", j_jn)
        self.assertIn("summary", j_jn)

        r_eq = client.get("/api/options-strategy-radar/equity-curves")
        self.assertEqual(r_eq.status_code, 200)
        j_eq = r_eq.json()
        self.assertTrue(j_eq["ok"])
        self.assertGreater(len(j_eq["portfolio"]["fixed_1k"]["curve"]), 10)
        self.assertGreater(len(j_eq["portfolio"]["compound_5pct"]["curve"]), 10)
        self.assertEqual(len(j_eq["strategies"]), 5)
        for st_eq in j_eq["strategies"]:
            self.assertGreater(len(st_eq["curve_fixed_1k"]), 5)

    @unittest.skipUnless(
        _has_live_mt5_or_catalog_cache(),
        "Requer MetaTrader5 real ou cache local data/b3_options_catalog_cache.json",
    )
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

        r_jn = client.get("/api/options-strategy-radar/journal", params={"refresh": 0})
        self.assertEqual(r_jn.status_code, 200)
        j_jn = r_jn.json()
        self.assertTrue(j_jn["ok"])
        self.assertIn("open", j_jn)
        self.assertIn("closed", j_jn)
        self.assertIn("summary", j_jn)

        r_eq = client.get("/api/options-strategy-radar/equity-curves")
        self.assertEqual(r_eq.status_code, 200)
        j_eq = r_eq.json()
        self.assertTrue(j_eq["ok"])
        self.assertGreater(len(j_eq["portfolio"]["fixed_1k"]["curve"]), 10)
        self.assertGreater(len(j_eq["portfolio"]["compound_5pct"]["curve"]), 10)
        self.assertEqual(len(j_eq["strategies"]), 5)
        for st_eq in j_eq["strategies"]:
            self.assertGreater(len(st_eq["curve_fixed_1k"]), 5)

    def test_zero_instant_phantom_profit_debit_and_credit(self):
        # 1) DEBIT spread: BUY leg1 at ask=1.65 (bid=1.55), SELL leg2 at bid=0.60 (ask=0.68)
        # Entry net debit = 1.65 - 0.60 = 1.05
        # Immediate t=0 liquidation: close BUY at bid=1.55, close SELL at ask=0.68 -> 1.55 - 0.68 = 0.87
        # Spread cost = (1.65 - 1.55) + (0.68 - 0.60) = 0.18 -> pnl at t=0 MUST be -0.18 * 100 = -18.00 (NEVER +200%!)
        debit_pos = {
            "unit": "DEBIT",
            "lot": 100,
            "entry_net_exec": 1.05,
            "tp_target_debit": 1.50,
            "sl_target_debit": 0.52,
            "legs": [
                {"action": "BUY", "type": "CE", "strike": 38.0, "ticker": "PETRA38"},
                {"action": "SELL", "type": "CE", "strike": 40.0, "ticker": "PETRA40"},
            ],
        }
        q_t0 = {
            "PETRA38": {"bid": 1.55, "ask": 1.65, "mid": 1.60, "spread_pct": 6.2, "quote_status": "LIVE_BOOK"},
            "PETRA40": {"bid": 0.60, "ask": 0.68, "mid": 0.64, "spread_pct": 12.5, "quote_status": "LIVE_BOOK"},
        }
        mtm_t0 = compute_position_mtm(debit_pos, q_t0, now_brt=datetime(2026, 12, 14, 14, 0, tzinfo=BRT))
        self.assertEqual(mtm_t0["mtm_book_status"], "BOOK_OK")
        self.assertAlmostEqual(mtm_t0["mtm_liq_unit"], 0.87, places=2)
        self.assertAlmostEqual(mtm_t0["pnl_liq_brl"], -18.0, places=2)
        self.assertLessEqual(mtm_t0["pnl_liq_brl"], 0.0)

        # Price moves favorably: leg1 bid=2.10, leg2 ask=0.70 -> liq=1.40 -> pnl=(1.40-1.05)*100=+35.0
        q_up = {
            "PETRA38": {"bid": 2.10, "ask": 2.16, "mid": 2.13, "spread_pct": 2.8, "quote_status": "LIVE_BOOK"},
            "PETRA40": {"bid": 0.64, "ask": 0.70, "mid": 0.67, "spread_pct": 9.0, "quote_status": "LIVE_BOOK"},
        }
        mtm_up = compute_position_mtm(debit_pos, q_up, now_brt=datetime(2026, 12, 14, 15, 0, tzinfo=BRT))
        self.assertAlmostEqual(mtm_up["pnl_liq_brl"], 35.0, places=2)

        # 2) CREDIT spread: SELL leg1 at bid=1.20 (ask=1.26), BUY leg2 at ask=0.45 (bid=0.40) -> entry credit = 0.75
        # Immediate t=0 liquidation cost: buy back leg1 at ask=1.26, sell leg2 at bid=0.40 -> close cost = 0.86
        # pnl = (0.75 - 0.86) * 100 = -11.00 (NEVER +200% or -200%!)
        credit_pos = {
            "unit": "CREDIT",
            "lot": 100,
            "entry_net_exec": 0.75,
            "legs": [
                {"action": "SELL", "type": "CE", "strike": 42.0, "ticker": "PETRA42"},
                {"action": "BUY", "type": "CE", "strike": 44.0, "ticker": "PETRA44"},
            ],
        }
        q_cr_t0 = {
            "PETRA42": {"bid": 1.20, "ask": 1.26, "mid": 1.23, "spread_pct": 4.9, "quote_status": "LIVE_BOOK"},
            "PETRA44": {"bid": 0.40, "ask": 0.45, "mid": 0.425, "spread_pct": 11.8, "quote_status": "LIVE_BOOK"},
        }
        mtm_cr_t0 = compute_position_mtm(credit_pos, q_cr_t0, now_brt=datetime(2026, 12, 14, 14, 0, tzinfo=BRT))
        self.assertAlmostEqual(mtm_cr_t0["mtm_liq_unit"], 0.86, places=2)
        self.assertAlmostEqual(mtm_cr_t0["pnl_liq_brl"], -11.0, places=2)
        self.assertLessEqual(mtm_cr_t0["pnl_liq_brl"], 0.0)

    def test_book_audit_rejects_bs_and_empty_book(self):
        bs_legs = [
            {"action": "BUY", "ticker": "VALEA558W3", "price": 3.20, "bid": 0.0, "ask": 0.0, "mid": 3.20, "spread_pct": None, "quote_status": "BS_THEORETICAL"},
            {"action": "BUY", "ticker": "VALEM558W3", "price": 1.90, "bid": 0.0, "ask": 0.0, "mid": 1.90, "spread_pct": None, "quote_status": "BS_THEORETICAL"},
        ]
        audit_bs = _compute_book_audit(bs_legs, "MT5_LIVE", unit="DEBIT")
        self.assertFalse(audit_bs["book_executable"])
        self.assertEqual(audit_bs["book_status"], "SEM_BOOK")

        wide_legs = [
            {"action": "BUY", "ticker": "ITUBA10", "price": 1.20, "bid": 0.90, "ask": 1.20, "mid": 1.05, "spread_pct": 28.6, "quote_status": "LIVE_BOOK"},
        ]
        audit_wide = _compute_book_audit(wide_legs, "MT5_LIVE", unit="DEBIT", max_spread_pct=15.0)
        self.assertFalse(audit_wide["book_executable"])
        self.assertEqual(audit_wide["book_status"], "SPREAD_LARGO")

        ok_legs = [
            {"action": "BUY", "ticker": "PETRL42", "price": 0.67, "bid": 0.66, "ask": 0.67, "mid": 0.665, "spread_pct": 1.5, "quote_status": "LIVE_BOOK"},
            {"action": "SELL", "ticker": "PETRL44", "price": 0.25, "bid": 0.25, "ask": 0.27, "mid": 0.26, "spread_pct": 7.7, "quote_status": "LIVE_BOOK"},
        ]
        audit_ok = _compute_book_audit(ok_legs, "MT5_LIVE", unit="DEBIT")
        self.assertTrue(audit_ok["book_executable"])
        self.assertEqual(audit_ok["book_status"], "BOOK_OK")
        self.assertAlmostEqual(audit_ok["spread_cost_unit"], 0.03, places=4)

    def test_journal_zero_repaint_immutability(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            jpath = os.path.join(tmpdir, "journal.json")
            journal = B3OptionsJournal(journal_path=jpath)
            t_now = datetime(2026, 12, 14, 14, 30, tzinfo=BRT)

            # Caso 1: ACTIVE porém book_executable=False (opção sem book) NÃO deve ser gravada
            screener_dirty = {
                "validated_opportunities": [
                    {
                        "id": "BT_LONG_STRADDLE_35DU",
                        "name": "Long Straddle 35du",
                        "status": "ACTIVE",
                        "symbol": "VALE3",
                        "expiry": "2027-01-15",
                        "bdays": 23,
                        "spot": 80.0,
                        "atm_iv": 32.0,
                        "data_source": "MT5_LIVE",
                        "book_status": "SEM_BOOK",
                        "book_executable": False,
                        "debit": 5.10,
                        "legs": [{"action": "BUY", "type": "CE", "strike": 80.0, "ticker": "VALEA80", "price": 3.0}],
                    }
                ]
            }
            res_dirty = journal.sync_auto_recommendations(screener_dirty, now_brt=t_now)
            self.assertEqual(res_dirty["added"], 0)
            self.assertEqual(res_dirty["skipped_no_book"], 1)

            # Caso 2: ACTIVE com book_executable=True é gravado uma única vez com entrada imutável
            screener_clean = {
                "validated_opportunities": [
                    {
                        "id": "BT_BULL_CALL_ITM_15DU",
                        "name": "Trava Alta ITM 15du",
                        "status": "ACTIVE",
                        "symbol": "PETR4",
                        "expiry": "2027-01-08",
                        "bdays": 16,
                        "spot": 38.50,
                        "atm_iv": 28.0,
                        "data_source": "MT5_LIVE",
                        "book_status": "BOOK_OK",
                        "book_executable": True,
                        "debit": 1.15,
                        "net_mid": 1.12,
                        "spread_cost_unit": 0.06,
                        "tp_target_debit": 1.57,
                        "exit_deadline_date": "2027-01-07",
                        "legs": [
                            {"action": "BUY", "type": "CE", "strike": 37.5, "ticker": "PETRA375", "price": 1.85, "bid": 1.82, "ask": 1.85, "bid_qty": 5000, "ask_qty": 3000, "spread_pct": 1.6, "quote_status": "LIVE_BOOK"},
                            {"action": "SELL", "type": "CE", "strike": 39.5, "ticker": "PETRA395", "price": 0.70, "bid": 0.70, "ask": 0.73, "bid_qty": 4000, "ask_qty": 6000, "spread_pct": 4.2, "quote_status": "LIVE_BOOK"},
                        ],
                    }
                ]
            }
            res1 = journal.sync_auto_recommendations(screener_clean, now_brt=t_now)
            self.assertEqual(res1["added"], 1)

            # Caso 3: nova rodada no mesmo dia com preço diferente NÃO repinta a entrada original!
            screener_changed = {
                "validated_opportunities": [
                    {
                        **screener_clean["validated_opportunities"][0],
                        "debit": 1.49,
                        "spot": 39.20,
                        "legs": [
                            {**screener_clean["validated_opportunities"][0]["legs"][0], "price": 2.40, "bid": 2.38, "ask": 2.40},
                            {**screener_clean["validated_opportunities"][0]["legs"][1], "price": 0.91, "bid": 0.91, "ask": 0.93},
                        ],
                    }
                ]
            }
            res2 = journal.sync_auto_recommendations(screener_changed, now_brt=t_now)
            self.assertEqual(res2["added"], 0)
            st = journal.get_state(now_brt=t_now)
            self.assertEqual(len(st["open"]), 1)
            self.assertAlmostEqual(st["open"][0]["entry_net_exec"], 1.15, places=2)
            self.assertAlmostEqual(st["open"][0]["legs"][0]["entry_exec_px"], 1.85, places=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
