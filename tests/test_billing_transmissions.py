# -*- coding: utf-8 -*-
"""Pagamentos > Asaas > Requisições: registro de cada pedido do webhook e de cada chamada à Asaas.

O que importa: recusados também ficam registrados, nenhum segredo ou dado pessoal chega ao registro, e gravar o
registro nunca derruba o webhook (a Asaas pausa a fila se receber erro).
"""

from __future__ import annotations

from dataclasses import replace
import json
import os
import tempfile
import unittest

from fastapi.testclient import TestClient
import httpx

from cloud_saas.app import create_app
from cloud_saas.billing.asaas import AsaasClient
from cloud_saas.billing.transmissions import redact, safe_headers
from tests.test_cloud_saas import _make_settings

ADMIN = {"X-Admin-Key": "test-admin-api-key"}
TOKEN = "token-do-ambiente-com-mais-de-24-chars"
KEY = "$aact_hmlg_ENV00000000000000000000000000000ENVK"
BASE = "/api/v1/admin/billing/asaas/requests"
EVENT = {
    "id": "evt_1", "event": "PAYMENT_CREATED",
    "payment": {"id": "pay_1", "customer": "cus_1", "value": 97.0, "externalReference": "mw:1",
                "customerName": "Fulano de Tal", "email": "fulano@exemplo.com", "cpfCnpj": "12345678909"},
}


class TransmissionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        s = replace(_make_settings(os.path.join(self._tmp.name, "t.db")), asaas_api_key=KEY, asaas_webhook_token=TOKEN)
        self.app = create_app(s)
        self.client = TestClient(self.app)
        self.db = self.app.state.db

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()

    def _post(self, token=TOKEN, body=None):
        headers = {"asaas-access-token": token} if token is not None else {}
        return self.client.post("/webhooks/asaas", content=json.dumps(body if body is not None else EVENT), headers=headers)

    def _rows(self, query=""):
        return self.client.get(BASE + query, headers=ADMIN).json()["requests"]

    def test_requires_admin(self):
        self.assertEqual(self.client.get(BASE).status_code, 401)
        self.assertEqual(self.client.get(BASE + "/1").status_code, 401)

    def test_rejected_request_is_recorded(self):
        self.assertEqual(self._post(token="errado").status_code, 401)
        self.assertEqual(self._post(token=None).status_code, 401)
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["direction"] == "in" and r["status_code"] == 401 and r["outcome"] == "invalid_token" for r in rows))
        detail = self.client.get(f"{BASE}/{rows[0]['id']}", headers=ADMIN).json()["request"]
        self.assertEqual(detail["request_headers"]["asaas-access-token"], "ausente")
        self.assertFalse(detail["steps"][0]["ok"])

    def test_accepted_request_has_steps_and_event(self):
        self.assertEqual(self._post().status_code, 200)
        (row,) = self._rows()
        self.assertEqual((row["status_code"], row["event_type"], row["event_id"]), (200, "PAYMENT_CREATED", row["event_id"]))
        detail = self.client.get(f"{BASE}/{row['id']}", headers=ADMIN).json()["request"]
        self.assertEqual(detail["request_headers"]["asaas-access-token"], "válido")
        self.assertEqual([s["step"] for s in detail["steps"]][:3], ["Conferir o token", "Ler o corpo", "Identificar o evento"])
        self.assertTrue(all(s["ok"] for s in detail["steps"]))

    def test_duplicate_is_marked(self):
        self._post()
        self._post()
        self.assertEqual([r["outcome"] for r in self._rows()][0], "duplicate")

    def test_invalid_json_is_recorded(self):
        r = self.client.post("/webhooks/asaas", content="nao-e-json", headers={"asaas-access-token": TOKEN})
        self.assertEqual(r.status_code, 200)
        (row,) = self._rows()
        self.assertEqual(row["outcome"], "invalid_json")
        self.assertEqual(len(self._rows("?errors=true")), 1)

    def test_no_secret_or_personal_data_in_any_stored_text(self):
        self._post()
        self._post(token="errado")
        rows = self.db.list_billing_transmissions(limit=10)
        blob = ""
        for r in rows:
            full = self.db.get_billing_transmission(r["id"])
            blob += json.dumps(full, ensure_ascii=False)
        for secret in (TOKEN, "errado", KEY, "12345678909", "fulano@exemplo.com", "Fulano de Tal"):
            self.assertNotIn(secret, blob, secret)
        self.assertIn("pay_1", blob)  # o que ajuda a depurar continua visível

    def test_filters(self):
        self._post()
        self._post(token="errado")
        self.assertEqual(len(self._rows("?direction=in")), 2)
        self.assertEqual(len(self._rows("?direction=out")), 0)
        errs = self._rows("?errors=true")
        self.assertEqual([r["status_code"] for r in errs], [401])

    def test_unknown_id_is_404(self):
        self.assertEqual(self.client.get(BASE + "/9999", headers=ADMIN).status_code, 404)

    def test_recording_failure_never_breaks_webhook(self):
        def boom(_row):
            raise RuntimeError("banco fora")
        self.db.add_billing_transmission = boom
        self.assertEqual(self._post().status_code, 200)
        self.assertEqual(self._post(token="errado").status_code, 401)

    def test_outbound_call_is_recorded_with_masked_body(self):
        def handler(request):
            return httpx.Response(200, json={"object": "customer", "id": "cus_9", "name": "Fulano", "email": "f@x.com"})
        client = AsaasClient(KEY, transport=httpx.MockTransport(handler), on_call=self.app.state.asaas_factory().__dict__["_on_call"])
        client.create_customer("Fulano de Tal", "fulano@exemplo.com", "12345678909", external_reference="mw:1")
        (row,) = self._rows("?direction=out")
        self.assertEqual((row["method"], row["path"], row["status_code"], row["outcome"]), ("POST", "/v3/customers", 200, "ok"))
        full = json.dumps(self.db.get_billing_transmission(row["id"]), ensure_ascii=False)
        for secret in (KEY, "12345678909", "fulano@exemplo.com", "Fulano de Tal"):
            self.assertNotIn(secret, full, secret)
        self.assertIn("mw:1", full)

    def test_outbound_failure_is_recorded_as_error(self):
        def handler(request):
            return httpx.Response(401, json={"errors": [{"description": "x"}]})
        client = AsaasClient(KEY, transport=httpx.MockTransport(handler), on_call=self.app.state.asaas_factory().__dict__["_on_call"])
        with self.assertRaises(Exception):
            client.check_credentials()
        (row,) = self._rows("?errors=true")
        self.assertEqual((row["direction"], row["status_code"], row["outcome"]), ("out", 401, "error"))


class RedactTests(unittest.TestCase):
    def test_redact_nested_and_key_like_strings(self):
        out = redact({"a": [{"cpfCnpj": "1", "id": "x"}], "msg": "chave $aact_hmlg_abcdefghijklmnopqrstuvwxyz1234 fim"})
        self.assertEqual(out["a"][0], {"cpfCnpj": "***", "id": "x"})
        self.assertNotIn("aact_hmlg", out["msg"])

    def test_account_balance_is_masked(self):
        self.assertEqual(redact({"balance": 1234.5, "object": "x"}), {"balance": "***", "object": "x"})

    def test_safe_headers_whitelist(self):
        h = safe_headers({"content-type": "application/json", "authorization": "Bearer x", "asaas-access-token": "segredo"}, "válido")
        self.assertEqual(h, {"content-type": "application/json", "asaas-access-token": "válido"})


if __name__ == "__main__":
    unittest.main()
