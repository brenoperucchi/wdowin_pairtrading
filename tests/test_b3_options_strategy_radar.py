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
    ema,
    implied_vol_bs,
    is_b3_business_day,
    is_iv_history_recording_window,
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

    def test_auto_radar_enabled_by_default_and_can_be_paused_via_env(self):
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
            with patch.dict(os.environ, {"AUTO_RADAR_ENABLED": "false"}, clear=False):
                res_paused = journal.sync_auto_recommendations(sample, now_brt=day1)
            self.assertEqual(res_paused["added"], 0)
            self.assertTrue(res_paused.get("paused"))
            self.assertEqual(len(journal.get_state(now_brt=day1)["open"]), 0)

            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("AUTO_RADAR_ENABLED", None)
                res_on = journal.sync_auto_recommendations(sample, now_brt=day1)
            self.assertEqual(res_on["added"], 1)
            self.assertEqual(len(journal.get_state(now_brt=day1)["open"]), 1)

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

    @staticmethod
    def _eval_setups_for_dte(
        bdays: int,
        spot: float = 40.0,
        vrp: float = 5.0,
        iv_rank60: float = 60.0,
        trend: dict | None = None,
    ) -> dict[str, dict]:
        radar = B3OptionsStrategyRadar()
        strikes = [36.0, 38.0, 40.0, 41.0, 42.0, 44.0]
        # Preços sintéticos consistentes garantindo débito/largura e R/R >= 0.85 válidos para todos os setups
        ce_px = {36.0: 4.50, 38.0: 2.80, 40.0: 1.50, 41.0: 0.90, 42.0: 0.50, 44.0: 0.15}
        pe_px = {36.0: 0.25, 38.0: 0.65, 40.0: 1.45, 41.0: 1.90, 42.0: 2.50, 44.0: 4.10}
        expiries_meta = [
            {"date": "2027-01-08", "bdays": 5, "kind": "Semanal"},
            {"date": "2027-01-15", "bdays": 15, "kind": "Mensal"},
            {"date": "2027-01-22", "bdays": 21, "kind": "Semanal"},
            {"date": "2027-02-19", "bdays": 35, "kind": "Mensal"},
        ]

        def _has_price(k: float, typ: str) -> bool:
            return k in (ce_px if typ == "CE" else pe_px)

        def _pick_strike(cands: list[float], target: float, typ: str | None = None, exclude=()) -> float:
            pool = [k for k in cands if k not in exclude] or list(cands)
            return min(pool, key=lambda k: abs(k - target))

        def _make_leg(k: float, typ: str, action: str) -> dict:
            px = (ce_px if typ == "CE" else pe_px)[k]
            return {
                "ticker": f"PETR{'A' if typ == 'CE' else 'M'}{int(k)}",
                "strike": k,
                "type": typ,
                "action": action,
                "price": px,
                "bid": round(max(px - 0.02, 0.01), 2),
                "ask": round(px + 0.02, 2),
                "mid": px,
                "spread_pct": 2.0,
                "quote_status": "LIVE_BOOK",
                "iv": 28.0,
            }

        tr = trend or {
            "available": True,
            "close": spot,
            "ema20": spot - 1.0,
            "ema50": spot - 2.0,
            "slope5": 0.45,
            "rsi14": 60.0,
            "chg1d": 0.5,
        }
        with patch("core.b3_options_strategy_radar.is_b3_live_hours", return_value=False):
            out = radar._evaluate_validated_setups_4y(
                symbol="PETR4",
                spot=spot,
                expiry_iso="2027-01-15",
                bdays=bdays,
                atm=40.0,
                atm_iv=28.0,
                rv20=28.0 - vrp,
                vrp=vrp,
                iv_rank60=iv_rank60,
                asset_tier="HIGH_PX",
                trend=tr,
                strikes=strikes,
                expiries_meta=expiries_meta,
                t_years=max(bdays, 1) / 252.0,
                em_frac=0.07,
                has_price_fn=_has_price,
                pick_strike_fn=_pick_strike,
                make_leg_fn=_make_leg,
                z_prob_fn=lambda *args, **kwargs: 55.0,
                data_source="MT5_EOD",
            )
        return {item["id"]: item for item in out}

    def test_o3_exact_bt_dte_windows(self):
        def _dte_ok(bdays: int, setup_id: str, **kw) -> tuple[bool, dict]:
            setups = self._eval_setups_for_dte(bdays, **kw)
            item = setups[setup_id]
            dte_crit = next(c for c in item["criteria"] if c["label"].startswith("Prazo "))
            return bool(dte_crit["ok"]), item

        # 1) ITM 15du: exato 13-17 (12 e 18 rejeitados)
        for bd, expected in ((12, False), (13, True), (15, True), (17, True), (18, False)):
            ok, item = _dte_ok(bd, "BT_BULL_CALL_ITM_15DU", vrp=5.0, iv_rank60=60.0)
            self.assertEqual(ok, expected, f"ITM bdays={bd}")
            self.assertEqual(item["dte_window"], "13-17 du")
            self.assertEqual(item["status"], "ACTIVE" if expected else "OTHER_DTE")

        # 2) ATM 5du & Bear Put 5du: exato 4-6 (3 e 7 rejeitados)
        for bd, expected in ((3, False), (4, True), (5, True), (6, True), (7, False)):
            ok_atm, item_atm = _dte_ok(bd, "BT_BULL_CALL_ATM_5DU", vrp=-2.0, iv_rank60=20.0)
            self.assertEqual(ok_atm, expected, f"ATM5 bdays={bd}")
            self.assertEqual(item_atm["dte_window"], "4-6 du")
            self.assertEqual(item_atm["status"], "ACTIVE" if expected else "OTHER_DTE")

            ok_bp, item_bp = _dte_ok(bd, "BT_BEAR_PUT_ITM_5DU", vrp=0.0, iv_rank60=50.0)
            self.assertEqual(ok_bp, expected, f"BearPut bdays={bd}")
            self.assertEqual(item_bp["dte_window"], "4-6 du")
            self.assertEqual(item_bp["status"], "ACTIVE" if expected else "OTHER_DTE")

        # 3) Long Straddle: exato 19-24 OU 30-45 (18, 25-29, 46 rejeitados)
        for bd, expected in (
            (18, False), (19, True), (24, True), (25, False),
            (28, False), (29, False), (30, True), (45, True), (46, False),
        ):
            ok_st, item_st = _dte_ok(bd, "BT_LONG_STRADDLE_35DU", vrp=4.0, iv_rank60=60.0)
            self.assertEqual(ok_st, expected, f"Straddle bdays={bd}")
            self.assertEqual(item_st["dte_window"], "19-24 / 30-45 du")
            self.assertEqual(item_st["status"], "ACTIVE" if expected else "OTHER_DTE")
        # Para 28 du fora da janela, deve sugerir vencimento dentro dos baldes testados (21 ou 35)
        _, st_28 = _dte_ok(28, "BT_LONG_STRADDLE_35DU", vrp=4.0, iv_rank60=60.0)
        self.assertIn(st_28["suggested_bdays"], (21, 35))

        # 4) Bull Call OTM: exato 13-17, 19-24, 30-45 (12, 18, 25, 29, 46 rejeitados)
        for bd, expected in (
            (12, False), (13, True), (17, True), (18, False), (19, True),
            (24, True), (25, False), (29, False), (30, True), (45, True), (46, False),
        ):
            ok_otm, item_otm = _dte_ok(bd, "BT_BULL_CALL_OTM_15_35DU", vrp=5.0, iv_rank60=60.0)
            self.assertEqual(ok_otm, expected, f"OTM bdays={bd}")
            self.assertEqual(item_otm["dte_window"], "13-17 / 19-24 / 30-45 du")
            self.assertEqual(item_otm["status"], "ACTIVE" if expected else "OTHER_DTE")

    def test_o4_straddle_requires_slope5(self):
        # Bull aligned + slope5 > 0 -> ACTIVE
        st_bull_ok = self._eval_setups_for_dte(
            21, spot=40.0, vrp=4.0, iv_rank60=60.0,
            trend={"available": True, "close": 40.0, "ema20": 39.0, "ema50": 38.0, "slope5": 0.35},
        )["BT_LONG_STRADDLE_35DU"]
        self.assertEqual(st_bull_ok["status"], "ACTIVE")

        # Bull aligned mas slope5 <= 0 -> bloqueado (WATCH)
        for bad_s5 in (0.0, -0.25, None):
            st_bull_bad = self._eval_setups_for_dte(
                21, spot=40.0, vrp=4.0, iv_rank60=60.0,
                trend={"available": True, "close": 40.0, "ema20": 39.0, "ema50": 38.0, "slope5": bad_s5},
            )["BT_LONG_STRADDLE_35DU"]
            self.assertEqual(st_bull_bad["status"], "WATCH", f"expected WATCH for slope5={bad_s5}")

        # Bear aligned + slope5 < 0 -> ACTIVE; slope5 >= 0 -> WATCH
        st_bear_ok = self._eval_setups_for_dte(
            35, spot=40.0, vrp=4.0, iv_rank60=60.0,
            trend={"available": True, "close": 40.0, "ema20": 41.0, "ema50": 42.0, "slope5": -0.40},
        )["BT_LONG_STRADDLE_35DU"]
        self.assertEqual(st_bear_ok["status"], "ACTIVE")

        st_bear_bad = self._eval_setups_for_dte(
            35, spot=40.0, vrp=4.0, iv_rank60=60.0,
            trend={"available": True, "close": 40.0, "ema20": 41.0, "ema50": 42.0, "slope5": 0.10},
        )["BT_LONG_STRADDLE_35DU"]
        self.assertEqual(st_bear_bad["status"], "WATCH")

        # Confere cálculo de trend["slope5"] dentro de _build_analysis_payload
        radar = B3OptionsStrategyRadar()
        closes = [30.0 + i * 0.2 for i in range(60)]
        expected_e20 = ema(closes, 20)
        expected_e20_5d = ema(closes[:-5], 20)
        expected_slope5 = round(((expected_e20 / expected_e20_5d) - 1.0) * 100.0, 4)

        def _opt(px, k, typ, tk):
            return {
                "ticker": tk, "strike": k, "type": typ, "american": False,
                "buyPrice1": round(px - 0.02, 2), "sellPrice1": round(px + 0.02, 2),
                "lastPrice": px, "midPrice": px, "spread_pct": 2.0, "quote_status": "LIVE_BOOK",
                "tick_time": None, "tick_age_sec": None, "bid_qty": 100, "ask_qty": 100,
                "impliedVolatility": 28.0, "openInterest": 5000.0, "changeinOpenInterest": 0.0,
                "oiCovered": 0.0, "oiUncovered": 0.0, "PChange": 0.0, "volume": 100,
                "is_live": False, "is_synthetic": False,
            }

        raw = {
            "symbol": "PETR4",
            "spot": closes[-1],
            "closes": closes,
            "exp_dates": ["2027-01-22"],
            "near": "2027-01-22",
            "dte_cal": 30,
            "bdays": 21,
            "t_years": 21.0 / 252.0,
            "grid": {
                40.0: {"ce": _opt(2.6, 40.0, "CE", "PETRA40"), "pe": _opt(0.5, 40.0, "PE", "PETRM40")},
                42.0: {"ce": _opt(1.5, 42.0, "CE", "PETRA42"), "pe": _opt(1.4, 42.0, "PE", "PETRM42")},
                44.0: {"ce": _opt(0.6, 44.0, "CE", "PETRA44"), "pe": _opt(2.8, 44.0, "PE", "PETRM44")},
            },
            "term_iv": 28.0,
            "data_source": "B3_EOD_FALLBACK",
            "timestamp": "21/12/2026 10:00:00 BRT",
        }
        with (
            patch.object(radar, "_iv_rank_and_update", return_value=60.0),
            patch.object(radar, "_bova_skew_rank_and_update", return_value=50.0),
        ):
            payload = radar._build_analysis_payload(raw, {"by_prefix": {}}, [])
        self.assertAlmostEqual(payload["trend"]["slope5"], expected_slope5, places=4)
        self.assertGreater(payload["trend"]["slope5"], 0.0)

    def test_o7_get_readonly_and_post_protected(self):
        from server import app, _run_options_radar_journal_cycle_sync
        from core.b3_options_strategy_radar import b3_options_strategy_radar_singleton
        from core.b3_options_journal import b3_options_journal_singleton

        client = TestClient(app)
        fake_screener = {"ok": True, "rows": [], "validated_opportunities": [], "near_opportunities": [], "errors": []}
        fake_state = {"ok": True, "open": [{"id": "p1"}], "closed": [], "summary": {}}

        with (
            patch.object(b3_options_strategy_radar_singleton, "run_screener", return_value=fake_screener) as m_sc,
            patch.object(b3_options_journal_singleton, "sync_auto_recommendations", return_value={"added": 0, "paused": True}) as m_sync,
            patch.object(b3_options_journal_singleton, "refresh_open_positions", return_value={**fake_state, "refreshed": True}) as m_ref,
            patch.object(b3_options_journal_singleton, "get_state", return_value=fake_state) as m_get,
        ):
            # 1) GETs públicos NÃO podem disparar sync nem refresh (nem com ?refresh=1)
            r_sc = client.get("/api/options-strategy-radar/screener")
            self.assertEqual(r_sc.status_code, 200)
            self.assertEqual(m_sc.call_count, 1)
            self.assertEqual(m_sync.call_count, 0)

            r_jn0 = client.get("/api/options-strategy-radar/journal")
            r_jn1 = client.get("/api/options-strategy-radar/journal", params={"refresh": 1})
            self.assertEqual(r_jn0.status_code, 200)
            self.assertEqual(r_jn1.status_code, 200)
            self.assertEqual(m_ref.call_count, 0)
            self.assertEqual(m_get.call_count, 2)

            # 2) POST via proxy (X-Forwarded-For) sem token configurado -> 403
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MW_RADAR_ADMIN_TOKEN", None)
                r_px1 = client.post("/api/options-strategy-radar/journal/refresh", headers={"X-Forwarded-For": "203.0.113.9"})
                r_px2 = client.post("/api/options-strategy-radar/journal/sync", headers={"CF-Connecting-IP": "203.0.113.9"})
                self.assertEqual(r_px1.status_code, 403)
                self.assertEqual(r_px2.status_code, 403)
                self.assertEqual(m_ref.call_count, 0)
                self.assertEqual(m_sync.call_count, 0)

                # Localhost sem proxy e sem token -> 200 OK
                r_loc1 = client.post("/api/options-strategy-radar/journal/refresh")
                r_loc2 = client.post("/api/options-strategy-radar/journal/sync")
                self.assertEqual(r_loc1.status_code, 200)
                self.assertEqual(r_loc2.status_code, 200)
                self.assertEqual(m_ref.call_count, 1)
                self.assertEqual(m_sync.call_count, 1)

            # 3) Com MW_RADAR_ADMIN_TOKEN: sem token ou errado -> 403; válido -> 200
            with patch.dict(os.environ, {"MW_RADAR_ADMIN_TOKEN": "radar-secret-42"}, clear=False):
                r_no_tok = client.post("/api/options-strategy-radar/journal/refresh")
                r_bad_tok = client.post("/api/options-strategy-radar/journal/sync", headers={"X-Radar-Token": "wrong"})
                self.assertEqual(r_no_tok.status_code, 403)
                self.assertEqual(r_bad_tok.status_code, 403)

                r_ok1 = client.post("/api/options-strategy-radar/journal/refresh", headers={"X-Radar-Token": "radar-secret-42"})
                r_ok2 = client.post("/api/options-strategy-radar/journal/sync", headers={"Authorization": "Bearer radar-secret-42"})
                self.assertEqual(r_ok1.status_code, 200)
                self.assertEqual(r_ok2.status_code, 200)
                self.assertEqual(m_ref.call_count, 2)
                self.assertEqual(m_sync.call_count, 2)

            # 4) Rotina agendada em background: em pregão atualiza MTM; sync só roda se AUTO_RADAR_ENABLED=true
            with (
                patch("core.b3_options_strategy_radar.is_b3_live_hours", return_value=True),
                patch("core.b3_options_journal.is_auto_radar_enabled", return_value=False),
            ):
                _run_options_radar_journal_cycle_sync(0.0, 300.0)
                self.assertEqual(m_ref.call_count, 3)
                self.assertEqual(m_sync.call_count, 2)

            with (
                patch("core.b3_options_strategy_radar.is_b3_live_hours", return_value=True),
                patch("core.b3_options_journal.is_auto_radar_enabled", return_value=True),
            ):
                new_ts = _run_options_radar_journal_cycle_sync(0.0, 300.0)
                self.assertGreater(new_ts, 0.0)
                self.assertEqual(m_ref.call_count, 4)
                self.assertEqual(m_sync.call_count, 3)

    def test_o5_iv_and_skew_history_require_business_day_window_and_live_book(self):
        import json as _json

        self.assertFalse(is_b3_business_day(date(2026, 12, 20)))  # domingo
        self.assertFalse(is_b3_business_day(date(2026, 12, 24)))  # véspera Natal
        self.assertTrue(is_b3_business_day(date(2026, 12, 22)))
        self.assertFalse(is_iv_history_recording_window(datetime(2026, 12, 20, 12, 0, tzinfo=BRT)))
        self.assertFalse(is_iv_history_recording_window(datetime(2026, 12, 22, 10, 30, tzinfo=BRT)))
        self.assertFalse(is_iv_history_recording_window(datetime(2026, 12, 22, 16, 30, tzinfo=BRT)))
        self.assertTrue(is_iv_history_recording_window(datetime(2026, 12, 22, 12, 0, tzinfo=BRT)))

        with tempfile.TemporaryDirectory() as tmpdir:
            iv_path = os.path.join(tmpdir, "iv.json")
            skew_path = os.path.join(tmpdir, "skew.json")
            seed_iv = {
                "ITUB4": [
                    {"date": f"2026-11-{d:02d}", "iv": 25.0}
                    for d in (2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 16, 17)
                ] + [{"date": "2026-12-13", "iv": 99.0}]  # domingo deve ser ignorado no IVR
            }
            seed_skew = {"BOVA11": [{"date": "2026-12-13", "skew": 99.0}]}
            with open(iv_path, "w", encoding="utf-8") as f:
                _json.dump(seed_iv, f)
            with open(skew_path, "w", encoding="utf-8") as f:
                _json.dump(seed_skew, f)

            radar = B3OptionsStrategyRadar()
            with (
                patch("core.b3_options_strategy_radar.IV_HISTORY_PATH", iv_path),
                patch("core.b3_options_strategy_radar.BOVA_SKEW_HISTORY_PATH", skew_path),
            ):
                # Rejeita fim de semana, fora de 11-16h, EOD/sem book e bdays fora de 15-28
                radar._iv_rank_and_update("ITUB4", 30.0, 21, data_source="MT5_LIVE", book_ok=True, now_brt=datetime(2026, 12, 20, 13, 0, tzinfo=BRT))
                radar._iv_rank_and_update("ITUB4", 30.0, 21, data_source="MT5_LIVE", book_ok=True, now_brt=datetime(2026, 12, 22, 9, 30, tzinfo=BRT))
                radar._iv_rank_and_update("ITUB4", 30.0, 21, data_source="MT5_EOD", book_ok=True, now_brt=datetime(2026, 12, 22, 12, 0, tzinfo=BRT))
                radar._iv_rank_and_update("ITUB4", 30.0, 21, data_source="MT5_LIVE", book_ok=False, now_brt=datetime(2026, 12, 22, 12, 0, tzinfo=BRT))
                radar._iv_rank_and_update("ITUB4", 30.0, 10, data_source="MT5_LIVE", book_ok=True, now_brt=datetime(2026, 12, 22, 12, 0, tzinfo=BRT))
                with open(iv_path, encoding="utf-8") as f:
                    self.assertFalse(any(x["date"] in ("2026-12-20", "2026-12-22") for x in _json.load(f)["ITUB4"]))

                # Aceita 11-16h em dia útil com MT5_LIVE + book_ok e prefere prazo mais próximo de 21 du
                ivr = radar._iv_rank_and_update("ITUB4", 26.0, 26, data_source="MT5_LIVE", book_ok=True, now_brt=datetime(2026, 12, 22, 12, 0, tzinfo=BRT))
                # Domingo 99.0 foi ignorado: 26.0 > todos os 12 dias de 25.0 -> 100.0
                self.assertEqual(ivr, 100.0)
                radar._iv_rank_and_update("ITUB4", 27.5, 20, data_source="MT5_LIVE", book_ok=True, now_brt=datetime(2026, 12, 22, 12, 5, tzinfo=BRT))
                radar._iv_rank_and_update("ITUB4", 29.0, 25, data_source="MT5_LIVE", book_ok=True, now_brt=datetime(2026, 12, 22, 12, 10, tzinfo=BRT))
                with open(iv_path, encoding="utf-8") as f:
                    saved_iv = _json.load(f)["ITUB4"]
                self.assertFalse(any(x["date"] == "2026-12-13" for x in saved_iv))
                rec22 = [x for x in saved_iv if x["date"] == "2026-12-22"][0]
                self.assertEqual(rec22["bdays"], 20)
                self.assertEqual(rec22["iv"], 27.5)

                # Skew: bloqueia EOD/sem book/fora da janela; grava MT5_LIVE + book_ok na janela
                radar._bova_skew_rank_and_update(3.5, data_source="MT5_LIVE", book_ok=False, now_brt=datetime(2026, 12, 22, 12, 0, tzinfo=BRT))
                radar._bova_skew_rank_and_update(3.5, data_source="MT5_LIVE", book_ok=True, now_brt=datetime(2026, 12, 22, 16, 10, tzinfo=BRT))
                radar._bova_skew_rank_and_update(2.8, data_source="MT5_LIVE", book_ok=True, now_brt=datetime(2026, 12, 22, 13, 0, tzinfo=BRT))
                with open(skew_path, encoding="utf-8") as f:
                    saved_sk = _json.load(f)["BOVA11"]
                self.assertEqual(saved_sk, [{"date": "2026-12-22", "skew": 2.8}])

    def test_o9_deadline_exit_requires_live_book_never_stale_mid(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            jpath = os.path.join(tmpdir, "journal.json")
            journal = B3OptionsJournal(journal_path=jpath)
            t_open = datetime(2026, 12, 15, 12, 0, tzinfo=BRT)
            t_dead = datetime(2026, 12, 22, 16, 45, tzinfo=BRT)
            opp = {
                "id": "BT_BULL_CALL_ATM_5DU",
                "name": "Trava ATM 5du",
                "status": "ACTIVE",
                "symbol": "PETR4",
                "expiry": "2026-12-23",
                "bdays": 5,
                "spot": 38.0,
                "atm_iv": 25.0,
                "data_source": "MT5_LIVE",
                "book_status": "BOOK_OK",
                "book_executable": True,
                "debit": 1.00,
                "tp_target_debit": 1.50,
                "sl_target_debit": 0.50,
                "exit_deadline_date": "2026-12-22",
                "legs": [
                    {"action": "BUY", "type": "CE", "strike": 38.0, "ticker": "PETRL38", "price": 1.50, "bid": 1.48, "ask": 1.50, "quote_status": "LIVE_BOOK"},
                    {"action": "SELL", "type": "CE", "strike": 40.0, "ticker": "PETRL40", "price": 0.50, "bid": 0.50, "ask": 0.52, "quote_status": "LIVE_BOOK"},
                ],
            }
            journal.sync_auto_recommendations({"validated_opportunities": [opp]}, now_brt=t_open, auto_enabled=True)

            # Sem book (apenas last velho): NÃO deve fechar no mid; deve ficar OPEN com PENDENTE_BOOK
            stale_radar = SimpleNamespace(
                fetch_ticker_quotes=lambda tks, **kw: {
                    "quotes": {
                        "PETRL38": {"bid": 0.0, "ask": 0.0, "last": 1.80, "mid": 1.80, "quote_status": "LAST_ONLY"},
                        "PETRL40": {"bid": 0.0, "ask": 0.0, "last": 0.60, "mid": 0.60, "quote_status": "LAST_ONLY"},
                    }
                }
            )
            st1 = journal.refresh_open_positions(stale_radar, now_brt=t_dead)
            self.assertEqual(len(st1["open"]), 1)
            self.assertEqual(len(st1["closed"]), 0)
            self.assertEqual(st1["open"][0]["exit_alert"], "PENDENTE_BOOK")

            # Com book real nas 2 pontas: fecha no preço de liquidação (1.30 - 0.40 = 0.90)
            live_radar = SimpleNamespace(
                fetch_ticker_quotes=lambda tks, **kw: {
                    "quotes": {
                        "PETRL38": {"bid": 1.30, "ask": 1.34, "mid": 1.32, "spread_pct": 3.0, "quote_status": "LIVE_BOOK"},
                        "PETRL40": {"bid": 0.38, "ask": 0.40, "mid": 0.39, "spread_pct": 5.1, "quote_status": "LIVE_BOOK"},
                    }
                }
            )
            st2 = journal.refresh_open_positions(live_radar, now_brt=t_dead)
            self.assertEqual(len(st2["open"]), 0)
            self.assertEqual(len(st2["closed"]), 1)
            self.assertAlmostEqual(st2["closed"][0]["exit_unit"], 0.90, places=2)
            self.assertEqual(st2["closed"][0]["exit_reason"], "Prazo D-1 / Venc. (Auto Book)")

    def test_o10_cap6_counts_paper_plus_auto_and_dedups_across_expiries(self):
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
                "legs": [
                    {"action": "BUY", "type": "CE", "strike": 40.0, "ticker": f"{sym[:4]}A40", "price": 1.40, "bid": 1.38, "ask": 1.40, "quote_status": "LIVE_BOOK"},
                    {"action": "BUY", "type": "PE", "strike": 40.0, "ticker": f"{sym[:4]}M40", "price": 1.10, "bid": 1.08, "ask": 1.10, "quote_status": "LIVE_BOOK"},
                ],
            }

        with tempfile.TemporaryDirectory() as tmpdir:
            jpath = os.path.join(tmpdir, "journal.json")
            journal = B3OptionsJournal(journal_path=jpath)
            now = datetime(2026, 12, 22, 12, 0, tzinfo=BRT)

            # 1) Posição PAPER em ITUB4 (Straddle) ocupa 1 vaga do ativo e do Cap-6, e bloqueia outro vencimento do mesmo setup
            journal.register_position({"mode": "PAPER", "symbol": "ITUB4", "setup_id": "BT_LONG_STRADDLE_35DU", "expiry": "2027-01-15", "unit": "DEBIT", "entry_net_exec": 2.5, "legs": _opp("ITUB4")["legs"]}, now_brt=now)
            r_dup = journal.sync_auto_recommendations({"validated_opportunities": [_opp("ITUB4", expiry="2027-01-22")]}, now_brt=now, auto_enabled=True)
            self.assertEqual(r_dup["added"], 0)
            self.assertEqual(r_dup["skipped_already_open"], 1)

            # 2) Outro setup no mesmo ITUB4 ocupa a 2ª vaga; um 3º setup no ITUB4 deve ser barrado pelo limite 2/ativo
            r_itub = journal.sync_auto_recommendations(
                {
                    "validated_opportunities": [
                        _opp("ITUB4", setup_id="BT_BULL_CALL_ITM_15DU", expiry="2027-01-08"),
                        _opp("ITUB4", setup_id="BT_BULL_CALL_ATM_5DU", expiry="2026-12-29"),
                    ]
                },
                now_brt=now,
                auto_enabled=True,
            )
            self.assertEqual(r_itub["added"], 1)
            self.assertEqual(r_itub["skipped_cap_limit"], 1)

            # 3) Cap-6 global somando PAPER (1) + AUTO (1) = 2 -> só cabem mais 4
            r_cap = journal.sync_auto_recommendations(
                {
                    "validated_opportunities": [
                        _opp("PETR4"),
                        _opp("VALE3"),
                        _opp("BOVA11"),
                        _opp("BBAS3"),
                        _opp("BBDC4"),
                    ]
                },
                now_brt=now,
                auto_enabled=True,
            )
            self.assertEqual(r_cap["added"], 4)
            self.assertEqual(r_cap["skipped_cap_limit"], 1)
            self.assertEqual(len(journal.get_state(now_brt=now)["open"]), 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
