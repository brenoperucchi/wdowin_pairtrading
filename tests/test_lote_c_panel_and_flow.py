# -*- coding: utf-8 -*-
"""Testes para Lote C: S-1 (portfolio ETag), S-2 (GZip + cache bytes), S-3 (watchdog) e F-9."""

import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

import keep_dashboards_alive
import server


def _make_sample_bars(n: int, base_px: float, step: float) -> list[dict]:
    bars = []
    for i in range(n):
        px = base_px + i * step
        bars.append(
            {
                "timestamp": 1766048400 + i * 300,
                "time": f"{9 + (i * 5) // 60:02d}:{(i * 5) % 60:02d}",
                "is_prev_day": False,
                "is_bar_closed": i < n - 1,
                "open": round(px, 2),
                "high": round(px + step, 2),
                "low": round(px - step, 2),
                "close": round(px + step * 0.5, 2),
                "buy_vol": 12500.0 + i * 10,
                "sell_vol": 11800.0 + i * 8,
                "delta_bar": 700.0 + i * 2,
                "cvd_total": float(700 * (i + 1)),
                "effective_force_bar": float(450 + i),
                "smart_swing_wave": float(900 + i * 3),
                "swing_impulse_3b": 500.0,
                "swing_divergence": None,
            }
        )
    return bars


def _build_heavy_snapshot() -> dict:
    bars_win = _make_sample_bars(114, 167500.0, 15.0)
    bars_wdo = _make_sample_bars(114, 5370.0, 0.5)
    big_days = [
        {"date": f"2026-{(m % 12) + 1:02d}-{(m % 28) + 1:02d}", "net": 150.0 + m, "trades": [{"id": t, "pnl": 42.5, "note": "X" * 120} for t in range(18)]}
        for m in range(120)
    ]
    return {
        "ok": True,
        "is_historical": False,
        "is_pre_market": False,
        "selected_date": "2026-12-21",
        "available_dates": ["2026-12-21", "2026-12-18"],
        "timestamp": 1797618600,
        "updated_at": "11:30:00",
        "WIN": {
            "asset": "WIN",
            "active_contract": "WING27",
            "source": "MT5_TICKS_LIVE (WING27)",
            "last_price": 168000.0,
            "vwap": 167910.0,
            "session_totals": {"buy_vol": 1400000.0, "sell_vol": 1350000.0, "delta": 50000.0, "auction_volume": 101104.0},
            "m5_cvd_series": [dict(b) for b in bars_win],
            "all_walls": [{"type": "Wall", "price": 165000.0 + k * 500, "width": 2, "buy_vol": 1000.0, "sell_vol": 900.0} for k in range(36)],
            "walls_radar": {"support_walls": [], "resistance_walls": [], "active_wall_alert": None},
            "caminho_a": {
                "m5_dealer_vs_flow_series": bars_win,
                "signals_log": [],
                "signals_scorecard": {"total_signals": 0},
                "asg_hud": {"window_dir": 1, "window_start_time": "09:00"},
            },
        },
        "WDO": {
            "asset": "WDO",
            "active_contract": "WDOF27",
            "source": "MT5_TICKS_LIVE (WDOF27)",
            "last_price": 5667.0,
            "vwap": 5665.0,
            "session_totals": {"buy_vol": 210000.0, "sell_vol": 205000.0, "delta": 5000.0, "auction_volume": 800.0},
            "m5_cvd_series": [dict(b) for b in bars_wdo],
            "all_walls": [{"type": "Wall", "price": 5600.0 + k * 10, "width": 2, "buy_vol": 500.0, "sell_vol": 450.0} for k in range(30)],
            "walls_radar": {"support_walls": [], "resistance_walls": [], "active_wall_alert": None},
            "caminho_a": {
                "m5_dealer_vs_flow_series": bars_wdo,
                "signals_log": [],
                "signals_scorecard": {"total_signals": 0},
                "asg_hud": {"window_dir": 1, "window_start_time": "09:00"},
            },
        },
        "caminho_b": {"ok": False},
        "portfolio_4_sistematicas": {
            "version": "bt_test_v1",
            "days": big_days,
            "live_days": big_days[-3:],
            "all_11_comparison": [{"id": f"R{i}", "blob": "Y" * 1000} for i in range(11)],
        },
    }


class TestLoteCPanelAndWatchdog(unittest.TestCase):
    def test_s1_s2_etapa1_slimming_etag_gzip_and_portfolio_endpoint(self):
        snap = _build_heavy_snapshot()
        with server._snapshot_bytes_lock:
            server._etapa1_bytes_cache.clear()
            server._portfolio_bytes_cache.clear()

        client = TestClient(server.app)
        with patch.object(server, "_get_compass_snapshot", return_value=snap):
            # 1) etapa1 sem portfolio deve ser < 400 KB sem gzip e trazer ETag + portfolio_4_sistematicas_meta
            r1 = client.get("/api/compass/etapa1")
            self.assertEqual(r1.status_code, 200)
            self.assertLess(len(r1.content), 400 * 1024)
            etag = r1.headers.get("etag")
            self.assertTrue(etag)
            body = r1.json()
            self.assertNotIn("portfolio_4_sistematicas", body)
            self.assertIn("portfolio_4_sistematicas_meta", body)
            self.assertEqual(body["portfolio_4_sistematicas_meta"]["endpoint"], "/api/compass/portfolio-backtest")
            self.assertNotIn("m5_cvd_series", body["WIN"])
            self.assertIn("m5_dealer_vs_flow_series", body["WIN"]["caminho_a"])

            # 2) If-None-Match retorna 304 Not Modified sem corpo
            r_304 = client.get("/api/compass/etapa1", headers={"If-None-Match": etag})
            self.assertEqual(r_304.status_code, 304)

            # 3) GZipMiddleware reduz carga quando cliente aceita gzip
            r_gz = client.get("/api/compass/etapa1", headers={"Accept-Encoding": "gzip"})
            self.assertEqual(r_gz.status_code, 200)
            self.assertEqual(r_gz.headers.get("content-encoding"), "gzip")

            # 4) Em cache, média de resposta < 50 ms
            t0 = time.perf_counter()
            for _ in range(5):
                rx = client.get("/api/compass/etapa1")
                self.assertEqual(rx.status_code, 200)
            avg_ms = ((time.perf_counter() - t0) / 5.0) * 1000.0
            self.assertLess(avg_ms, 50.0, f"etapa1 em cache levou {avg_ms:.1f} ms (> 50 ms)")

            # 5) Endpoint dedicado do portfólio com ETag e 304
            rp1 = client.get("/api/compass/portfolio-backtest")
            self.assertEqual(rp1.status_code, 200)
            p_etag = rp1.headers.get("etag")
            self.assertTrue(p_etag)
            rp_json = rp1.json()
            self.assertTrue(rp_json["available"])
            self.assertEqual(len(rp_json["portfolio_4_sistematicas"]["days"]), 120)
            rp_304 = client.get("/api/compass/portfolio-backtest", headers={"If-None-Match": p_etag})
            self.assertEqual(rp_304.status_code, 304)

    def test_s3_watchdog_and_health_heartbeat(self):
        env = keep_dashboards_alive._utf8_env()
        self.assertEqual(env.get("PYTHONUNBUFFERED"), "1")
        self.assertGreaterEqual(keep_dashboards_alive.BACKEND_8080_GRACE_SEC, 120.0)

        spawned_cmds = []
        with (
            patch.object(keep_dashboards_alive, "kill_port_processes"),
            patch.object(keep_dashboards_alive, "_write_backend_start_stamp"),  # não mexer na carência do vigia real
            patch.object(
                keep_dashboards_alive,
                "_spawn_detached",
                side_effect=lambda cmd, cwd, log_name, env=None: (spawned_cmds.append(cmd), SimpleNamespace(pid=43210))[1],
            ),
            patch.object(keep_dashboards_alive, "log"),
        ):
            keep_dashboards_alive.start_backend_8080()
        self.assertTrue(spawned_cmds and "-u" in spawned_cmds[0])

        with tempfile.TemporaryDirectory() as tmpdir:
            hb_file = os.path.join(tmpdir, "server_8080.heartbeat")
            with (
                patch.object(server, "_HEARTBEAT_PATH", hb_file),
                patch.object(keep_dashboards_alive, "BACKEND_HEARTBEAT_FILE", hb_file),
            ):
                server._write_heartbeat_file()
                self.assertTrue(keep_dashboards_alive.is_backend_heartbeat_fresh(max_age_sec=15.0))
                with open(hb_file, "w", encoding="utf-8") as f:
                    f.write(f"{time.time() - 60.0:.3f} 1234")
                self.assertFalse(keep_dashboards_alive.is_backend_heartbeat_fresh(max_age_sec=15.0))

        client = TestClient(server.app)
        rh = client.get("/health")
        self.assertEqual(rh.status_code, 200)
        h_json = rh.json()
        self.assertIn("pid", h_json)
        self.assertIn("uptime_sec", h_json)
        self.assertIn("heartbeat_ts", h_json)
        self.assertIn("heartbeat_age_sec", h_json)

    def test_f7_pro_mode_no_estimated_layers_when_mt5(self):
        import json
        from datetime import datetime, timezone
        import numpy as np
        from core.profit_mt5_flow_engine import SymbolMicrostructureState, strip_mt5_estimated_layers
        from core.gex_live_dealer_engine import gex_dealer_engine_singleton
        from scripts.painel_publico import _sanitize_etapa1, _sanitize_etapa1_5176

        forbidden_keys = {
            "makers_pct",
            "makers_pct_bar",
            "inst_delta",
            "inst_aggr_delta",
            "inst_pass_delta",
            "retail_delta",
            "ret_delta_bar",
            "hft_delta_bar",
            "hft_vol_bar",
            "hft_churn_pct",
            "rlp_vol",
            "rlp_pct",
            "rlp_share_pct",
            "rlp_delta",
            "cvd_inst",
            "cvd_retail",
            "cvd_hft",
            "cvd_rlp",
            "brokers",
            "top_buyers",
            "top_sellers",
            "top_wall_brokers",
        }

        def _collect_forbidden(obj, path="", out=None):
            if out is None:
                out = []
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if k in forbidden_keys:
                        out.append(f"{path}.{k}")
                    _collect_forbidden(v, f"{path}.{k}", out)
            elif isinstance(obj, list):
                for i, v in enumerate(obj):
                    _collect_forbidden(v, f"{path}[{i}]", out)
            return out

        day = "2026-12-21"
        t0 = int(datetime(2026, 12, 21, 9, 5, 0, tzinfo=timezone.utc).timestamp())
        win_st = SymbolMicrostructureState("WIN", 50, 10, 5.0, 60.0)
        win_st.reset_session(day)
        win_st.walls = [{"type": "Wall", "price": 168000.0, "width": 3, "label": "W3"}, {"type": "GammaFlip", "price": 170500.0, "width": 2, "label": "Flip"}]
        win_st._init_wall_stats()
        win_st.ingest_batch_vectorized(
            np.array([t0, t0 + 300, t0 + 600], dtype=np.int64),
            np.array([167950.0, 168000.0, 168080.0], dtype=np.float64),
            np.array([120.0, 80.0, 15.0], dtype=np.float64),
            np.array([1, -1, 1], dtype=np.int8),
        )
        wdo_st = SymbolMicrostructureState("WDO", 20, 5, 0.5, 2.5)
        wdo_st.reset_session(day)
        wdo_st.walls = [{"type": "Wall", "price": 5670.0, "width": 2, "label": "W2"}, {"type": "GammaFlip", "price": 5380.0, "width": 2, "label": "Flip"}]
        wdo_st._init_wall_stats()
        wdo_st.ingest_batch_vectorized(
            np.array([t0, t0 + 300, t0 + 600], dtype=np.int64),
            np.array([5668.0, 5670.0, 5672.0], dtype=np.float64),
            np.array([30.0, 10.0, 4.0], dtype=np.float64),
            np.array([1, -1, 1], dtype=np.int8),
        )

        win_payload = win_st.get_summary_payload()
        wdo_payload = wdo_st.get_summary_payload()
        self.assertEqual(win_payload["flow_mode"], "MT5_MEASURED_ONLY")
        self.assertFalse(win_payload["brokers_available"])
        self.assertEqual(wdo_payload["flow_mode"], "MT5_MEASURED_ONLY")
        self.assertFalse(wdo_payload["brokers_available"])

        win_payload["caminho_a"] = gex_dealer_engine_singleton.analyze_asset(win_payload)
        wdo_payload["caminho_a"] = gex_dealer_engine_singleton.analyze_asset(wdo_payload)
        strip_mt5_estimated_layers(win_payload)
        strip_mt5_estimated_layers(wdo_payload)

        snap = {
            "ok": True,
            "is_historical": False,
            "is_pre_market": False,
            "selected_date": day,
            "available_dates": [day],
            "timestamp": t0 + 600,
            "updated_at": "09:15:00",
            "WIN": win_payload,
            "WDO": wdo_payload,
            "caminho_b": {"ok": False},
        }
        with server._snapshot_bytes_lock:
            server._etapa1_bytes_cache.clear()
        client = TestClient(server.app)
        with patch.object(server, "_get_compass_snapshot", return_value=snap):
            r = client.get("/api/compass/etapa1")
            self.assertEqual(r.status_code, 200)
            self.assertLess(len(r.content), 400 * 1024)
            body = r.json()
            for sym in ("WIN", "WDO"):
                hits = _collect_forbidden(body[sym], sym)
                self.assertEqual(hits, [], f"Campos estimados vazaram em {sym}: {hits}")
                st = body[sym]["session_totals"]
                self.assertIn("buy_vol", st)
                self.assertIn("sell_vol", st)
                self.assertIn("total_delta", st)
                self.assertIn("auction_volume", st)
                series = body[sym]["caminho_a"]["m5_dealer_vs_flow_series"]
                self.assertTrue(series)
                for req_k in ("delta_bar", "cvd_total", "effective_force_bar", "smart_swing_wave"):
                    self.assertIn(req_k, series[-1])

            for fn_name, sanitizer in (("5178", _sanitize_etapa1), ("5176", _sanitize_etapa1_5176)):
                cleaned = json.loads(sanitizer(r.content))
                for sym in ("WIN", "WDO"):
                    hits = _collect_forbidden(cleaned[sym], f"{fn_name}.{sym}")
                    self.assertEqual(hits, [], f"Sanitizer {fn_name} deixou vazar em {sym}: {hits}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
