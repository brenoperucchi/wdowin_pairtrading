# -*- coding: utf-8 -*-
"""Radar de opções no site (18/12/2026).

Antes as rotas /api/options-strategy-radar/* só existiam no server.py; a API do site respondia 404 e a aba mostrava
"Falha ao analisar PETR4". Agora o radar roda à parte (scripts/options_radar_worker.py), o publicador envia o
resultado como snapshots "pro" e a API serve daí. Ativo/vencimento ainda não calculado entra numa fila que o
publicador busca com assinatura HMAC.
"""
from __future__ import annotations

import os
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

from cloud_saas.app import create_app
from cloud_saas.security import compute_push_signature
from scripts.cloud_publisher import _options_radar_snapshots
from scripts.options_radar_worker import analyze_key
from tests.test_cloud_saas import _make_settings, _signed_push_request


class OptionsRadarSaasTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.settings = _make_settings(os.path.join(self._tmp.name, "t.db"))
        self.app = create_app(self.settings)
        self.client = TestClient(self.app)
        body = {"email": "pro_radar@mw.com", "password": "StrongPassword!123", "full_name": "T", "plan": "pro",
                "status": "active", "days": 30, "terms_version": self.settings.terms_version}
        r = self.client.post("/api/v1/admin/users", json=body, headers={"X-Admin-Key": self.settings.admin_api_key})
        self.assertEqual(r.status_code, 200, r.text)
        tok = self.client.post("/auth/login", json={"email": "pro_radar@mw.com", "password": "StrongPassword!123",
                                                    "device_fp": "fp-r"}).json()["access_token"]
        self.h = {"Authorization": f"Bearer {tok}"}

    def tearDown(self) -> None:
        self.app.state.db.close()
        self._tmp.cleanup()

    def _push_bundle(self, bundle: dict) -> None:
        payload = {"producer_id": "vps-01", "producer_role": "primary",
                   "snapshots": {"pro": _options_radar_snapshots(bundle)}}
        self.assertEqual(_signed_push_request(self.client, self.settings.push_hmac_secret, payload).status_code, 200)

    def _requests(self, secret: str | None = None):
        ts = str(int(time.time()))
        sig = compute_push_signature(secret or self.settings.push_hmac_secret, ts, "vps-01", "primary", b"")
        return self.client.get("/internal/v1/options-radar/requests", headers={
            "X-MW-Timestamp": ts, "X-MW-Producer-Id": "vps-01", "X-MW-Producer-Role": "primary", "X-MW-Signature": sig})

    def test_rotas_servem_o_que_o_worker_publicou(self) -> None:
        now = time.time()
        self._push_bundle({
            "screener": {"ok": True, "rows": [{"symbol": "PETR4"}]},
            "win_context": {"ok": True, "symbol": "BOVA11"},
            "equity_curves": {"ok": False, "error": "ainda não gerado"},
            "journal": {"ok": True, "open": [], "closed": []},
            "quotes": {"PETRA400": {"bid": 1.0}}, "quotes_timestamp": "18/12/2026 12:00:00",
            "analyze": {analyze_key("PETR4"): {"ok": True, "symbol": "PETR4", "expiry": "2026-12-23",
                                               "radar_generated_at": now}},
        })
        self.assertEqual(self.client.get("/api/options-strategy-radar/screener", headers=self.h).json()["rows"][0]["symbol"], "PETR4")
        self.assertEqual(self.client.get("/api/options-strategy-radar/win-context", headers=self.h).json()["symbol"], "BOVA11")
        self.assertTrue(self.client.get("/api/options-strategy-radar/journal?refresh=1", headers=self.h).json()["ok"])
        self.assertFalse(self.client.get("/api/options-strategy-radar/equity-curves", headers=self.h).json()["ok"])
        r = self.client.get("/api/options-strategy-radar/analyze?symbol=PETR4", headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        q = self.client.get("/api/options-strategy-radar/quotes?tickers=PETRA400", headers=self.h).json()
        self.assertEqual(q["quotes"], {"PETRA400": {"bid": 1.0}})
        self.assertEqual(self._requests().json()["requests"], [])

    def test_ativo_nao_calculado_entra_na_fila(self) -> None:
        r = self.client.get("/api/options-strategy-radar/analyze?symbol=WEGE3&expiry=2027-01-15", headers=self.h).json()
        self.assertFalse(r["ok"])
        self.assertTrue(r["pending"])
        self.client.get("/api/options-strategy-radar/quotes?tickers=WEGEA300", headers=self.h)
        reqs = self._requests().json()["requests"]
        kinds = sorted((x["kind"], x.get("symbol") or ",".join(x.get("tickers") or [])) for x in reqs)
        self.assertEqual(kinds, [("analyze", "WEGE3"), ("quotes", "WEGEA300")])
        self.assertEqual([x.get("expiry") for x in reqs if x["kind"] == "analyze"], ["2027-01-15"])

    def test_fila_exige_assinatura(self) -> None:
        self.assertEqual(self._requests(secret="errada").status_code, 401)

    def test_rotas_exigem_login_e_diario_e_so_leitura(self) -> None:
        self.assertEqual(self.client.get("/api/options-strategy-radar/screener").status_code, 401)
        for method, path in (("post", "/api/options-strategy-radar/journal/register"),
                             ("post", "/api/options-strategy-radar/journal/close"),
                             ("delete", "/api/options-strategy-radar/journal/x1")):
            r = getattr(self.client, method)(path, headers=self.h)
            self.assertEqual(r.status_code, 403)
            self.assertIn("só leitura", r.json()["error"])


if __name__ == "__main__":
    unittest.main()
