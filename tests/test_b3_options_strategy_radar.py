# -*- coding: utf-8 -*-
"""Testes do Radar de Estratégias de Opções B3 e endpoints FastAPI."""

import math
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from fastapi.testclient import TestClient

from core.b3_options_journal import B3OptionsJournal, compute_position_mtm
from core.b3_options_strategy_radar import (
    BRT,
    CATALOG_CACHE_PATH,
    B3OptionsStrategyRadar,
    DEFAULT_SYMBOLS,
    _compute_book_audit,
    b3_national_holidays,
    bs_greeks,
    business_days_between,
    implied_vol_bs,
    subtract_business_days,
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
            res_dirty = journal.sync_auto_recommendations(screener_dirty, now_brt=t_now, auto_enabled=True)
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
            res1 = journal.sync_auto_recommendations(screener_clean, now_brt=t_now, auto_enabled=True)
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
            res2 = journal.sync_auto_recommendations(screener_changed, now_brt=t_now, auto_enabled=True)
            self.assertEqual(res2["added"], 0)
            st = journal.get_state(now_brt=t_now)
            self.assertEqual(len(st["open"]), 1)
            self.assertAlmostEqual(st["open"][0]["entry_net_exec"], 1.15, places=2)
            self.assertAlmostEqual(st["open"][0]["legs"][0]["entry_exec_px"], 1.85, places=2)

    def test_b3_holiday_business_days_match_profit_dtes(self):
        start = date(2026, 12, 16)
        self.assertIn(date(2026, 12, 24), b3_national_holidays(2026))
        self.assertIn(date(2026, 12, 25), b3_national_holidays(2026))
        self.assertIn(date(2026, 12, 31), b3_national_holidays(2026))
        self.assertIn(date(2027, 1, 1), b3_national_holidays(2027))
        self.assertIn(date(2027, 2, 8), b3_national_holidays(2027))
        self.assertIn(date(2027, 2, 9), b3_national_holidays(2027))
        self.assertIn(date(2027, 3, 26), b3_national_holidays(2027))
        self.assertIn(date(2027, 4, 21), b3_national_holidays(2027))
        self.assertIn(date(2027, 5, 27), b3_national_holidays(2027))

        # O-2: 15/12/2026 -> 15/01/2027 = 19 dias úteis (descontando 24/12, 25/12, 31/12 e 01/01)
        self.assertEqual(business_days_between(date(2026, 12, 15), date(2027, 1, 15)), 19)

        expected = [
            (date(2027, 1, 15), 18),
            (date(2027, 1, 22), 23),
            (date(2027, 2, 19), 41),
            (date(2027, 3, 19), 61),
            (date(2027, 4, 16), 80),
            (date(2027, 5, 21), 104),
            (date(2027, 6, 18), 123),
        ]
        for exp_dt, dte in expected:
            self.assertEqual(business_days_between(start, exp_dt), dte, f"DTE mismatch for {exp_dt}")

        # 5 du antes de 15/01/2027 = 08/01/2027; 5 du antes de 04/01/2027 pula 01/01, 31/12, 25/12 e 24/12
        self.assertEqual(subtract_business_days(date(2027, 1, 15), 5), date(2027, 1, 8))
        self.assertEqual(subtract_business_days(date(2027, 1, 4), 5), date(2026, 12, 22))

    def test_journal_cross_day_dedup_and_cap6(self):
        def _opp(sym, setup_id="BT_LONG_STRADDLE_35DU", expiry="2027-01-15"):
            return {
                "id": setup_id,
                "name": setup_id,
                "status": "ACTIVE",
                "symbol": sym,
                "expiry": expiry,
                "bdays": 20,
                "spot": 40.0,
                "atm_iv": 28.0,
                "data_source": "MT5_LIVE",
                "book_status": "BOOK_OK",
                "book_executable": True,
                "debit": 2.50,
                "net_mid": 2.48,
                "spread_cost_unit": 0.04,
                "tp_target_debit": 3.75,
                "exit_deadline_date": "2027-01-08",
                "legs": [
                    {"action": "BUY", "type": "CE", "strike": 40.0, "ticker": f"{sym[:4]}A40", "price": 1.40, "bid": 1.38, "ask": 1.40, "bid_qty": 1000, "ask_qty": 1000, "spread_pct": 1.4, "quote_status": "LIVE_BOOK"},
                    {"action": "BUY", "type": "PE", "strike": 40.0, "ticker": f"{sym[:4]}M40", "price": 1.10, "bid": 1.08, "ask": 1.10, "bid_qty": 1000, "ask_qty": 1000, "spread_pct": 1.8, "quote_status": "LIVE_BOOK"},
                ],
            }

        with tempfile.TemporaryDirectory() as tmpdir:
            jpath = os.path.join(tmpdir, "journal.json")
            journal = B3OptionsJournal(journal_path=jpath)
            day1 = datetime(2026, 12, 15, 11, 54, tzinfo=BRT)
            day2 = datetime(2026, 12, 16, 11, 54, tzinfo=BRT)

            r1 = journal.sync_auto_recommendations({"validated_opportunities": [_opp("PETR4")]}, now_brt=day1, auto_enabled=True)
            self.assertEqual(r1["added"], 1)

            # Dia seguinte: mesma estrutura ainda OPEN nao deve duplicar!
            r2 = journal.sync_auto_recommendations({"validated_opportunities": [_opp("PETR4")]}, now_brt=day2, auto_enabled=True)
            self.assertEqual(r2["added"], 0)
            self.assertEqual(r2["skipped_already_open"], 1)

            # Max 2 por ativo + Cap 6 global
            many = [
                _opp("PETR4", setup_id="BT_BULL_CALL_ITM_15DU", expiry="2027-01-08"),
                _opp("PETR4", setup_id="BT_BULL_CALL_ATM_5DU", expiry="2026-12-23"),
                _opp("VALE3", expiry="2027-01-15"),
                _opp("VALE3", setup_id="BT_BULL_CALL_ITM_15DU", expiry="2027-01-08"),
                _opp("ITUB4", expiry="2027-01-15"),
                _opp("BOVA11", expiry="2027-01-15"),
                _opp("BBAS3", expiry="2027-01-15"),
                _opp("BBDC4", expiry="2027-01-15"),
            ]
            r3 = journal.sync_auto_recommendations({"validated_opportunities": many}, now_brt=day2, auto_enabled=True)
            st = journal.get_state(now_brt=day2)
            self.assertEqual(len(st["open"]), 6)
            self.assertGreater(r3["skipped_cap_limit"], 0)
            petr_count = sum(1 for e in st["open"] if e["symbol"] == "PETR4")
            self.assertEqual(petr_count, 2)

    def test_auto_radar_paused_by_default(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            jpath = os.path.join(tmpdir, "journal.json")
            journal = B3OptionsJournal(journal_path=jpath)
            day1 = datetime(2026, 12, 15, 11, 54, tzinfo=BRT)
            sample = {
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
                        "legs": [
                            {"action": "BUY", "type": "CE", "strike": 37.5, "ticker": "PETRA375", "price": 1.85},
                            {"action": "SELL", "type": "CE", "strike": 39.5, "ticker": "PETRA395", "price": 0.70},
                        ],
                    }
                ]
            }
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("AUTO_RADAR_ENABLED", None)
                res_paused = journal.sync_auto_recommendations(sample, now_brt=day1)
            self.assertEqual(res_paused["added"], 0)
            self.assertTrue(res_paused.get("paused"))
            self.assertEqual(len(journal.get_state(now_brt=day1)["open"]), 0)

    def test_fetch_ticker_quotes_preserves_tick_on_dom_timeout(self):
        radar = B3OptionsStrategyRadar()
        fixed_now = datetime(2026, 12, 16, 14, 30, 0, tzinfo=BRT)
        tick_epoch = int(datetime(2026, 12, 16, 14, 29, 55, tzinfo=timezone.utc).timestamp())

        fake_mt5 = SimpleNamespace(
            symbol_info=lambda tk: SimpleNamespace(select=True, last=1.27, session_close=1.27),
            symbol_select=lambda tk, flag: True,
            symbol_info_tick=lambda tk: SimpleNamespace(time=tick_epoch, bid=1.24, ask=1.26, last=1.27),
        )
        fake_book = {
            "PETRA424": {"bid": 0.0, "ask": 0.0, "bid_qty": 0, "ask_qty": 0, "bid_levels": 0, "ask_levels": 0, "has_book": False},
            "PETRM424": {"bid": 1.27, "ask": 0.0, "bid_qty": 500, "ask_qty": 0, "bid_levels": 1, "ask_levels": 0, "has_book": True},
        }

        class _FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_now if tz is not None else fixed_now.replace(tzinfo=None)

        with (
            patch("core.b3_options_strategy_radar.mt5", fake_mt5),
            patch("core.b3_options_strategy_radar.is_b3_live_hours", return_value=True),
            patch("core.b3_options_strategy_radar.datetime", _FakeDatetime),
            patch.object(radar, "_ensure_mt5", return_value=True),
            patch.object(radar, "_fetch_mt5_book_top", return_value=fake_book),
        ):
            res = radar.fetch_ticker_quotes(["PETRA424", "PETRM424"], include_book=True)

        q = res["quotes"]
        # DOM timeout (has_book=False) preserves valid tick.bid/tick.ask as LIVE_BOOK
        self.assertEqual(q["PETRA424"]["quote_status"], "LIVE_BOOK")
        self.assertAlmostEqual(q["PETRA424"]["bid"], 1.24, places=2)
        self.assertAlmostEqual(q["PETRA424"]["ask"], 1.26, places=2)
        # Real one-sided book (has_book=True, ask_levels=0) downgrades to LAST_ONLY
        self.assertEqual(q["PETRM424"]["quote_status"], "LAST_ONLY")
        self.assertAlmostEqual(q["PETRM424"]["bid"], 1.27, places=2)
        self.assertAlmostEqual(q["PETRM424"]["ask"], 0.0, places=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
