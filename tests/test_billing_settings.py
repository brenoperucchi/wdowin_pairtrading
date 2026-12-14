# -*- coding: utf-8 -*-
"""Pagamentos > Asaas: configuração da Asaas feita pelo painel administrativo.

Garante o que importa para um segredo de pagamento: nunca volta ao navegador, fica cifrado no banco, o painel manda
sobre o ambiente sem reiniciar o serviço e a chave de produção exige confirmação. A Asaas é simulada por
httpx.MockTransport: nada aqui fala com a rede.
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
from cloud_saas.billing.settings import BillingSettings, SettingsError
from tests.test_cloud_saas import _make_settings

ADMIN = {"X-Admin-Key": "test-admin-api-key"}
SANDBOX_KEY = "$aact_hmlg_000000000000000000000000000000AAAA1111"
PROD_KEY = "$aact_prod_000000000000000000000000000000BBBB2222"
URL = "/api/v1/admin/billing/asaas"


class AsaasSettingsEndpointTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.settings = replace(
            _make_settings(os.path.join(self._tmp.name, "t.db")),
            asaas_api_key="$aact_hmlg_ENV00000000000000000000000000000ENVK",
            asaas_webhook_token="token-do-ambiente-com-mais-de-24-chars",
        )
        self.app = create_app(self.settings)
        self.client = TestClient(self.app)
        self.db = self.app.state.db
        self.bs = self.app.state.billing_settings
        self.asaas_calls: list[str] = []

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()

    def _put(self, body):
        return self.client.put(URL, json=body, headers=ADMIN)

    # ── acesso ──────────────────────────────────────────────────────────────────

    def test_requires_admin(self):
        self.assertEqual(self.client.get(URL).status_code, 401)
        self.assertEqual(self.client.put(URL, json={}).status_code, 401)
        self.assertEqual(self.client.post(URL + "/test").status_code, 401)
        self.assertEqual(self.client.delete(URL + "/asaas_api_key").status_code, 401)
        self.assertEqual(self.client.post(URL + "/webhook-token").status_code, 401)

    # ── segredos nunca voltam ───────────────────────────────────────────────────

    def test_get_shows_only_origin_and_last4_of_env_secrets(self):
        body = self.client.get(URL, headers=ADMIN).json()
        f = body["fields"]["asaas_api_key"]
        self.assertEqual((f["configured"], f["source"], f["last4"]), (True, "ambiente", "ENVK"))
        self.assertNotIn("value", f)
        self.assertNotIn("ENV000000", json.dumps(body))
        self.assertEqual(body["environment"], "sandbox")

    def test_saved_secret_is_encrypted_and_never_returned(self):
        r = self._put({"asaas_api_key": SANDBOX_KEY})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn(SANDBOX_KEY, r.text)
        f = r.json()["fields"]["asaas_api_key"]
        self.assertEqual((f["source"], f["last4"]), ("painel", "1111"))
        stored = self.db.get_billing_settings()["asaas_api_key"]
        self.assertTrue(stored["is_secret"])
        self.assertNotIn(SANDBOX_KEY, stored["value"])
        self.assertNotIn("hmlg", stored["value"])
        self.assertEqual(self.bs.api_key, SANDBOX_KEY)   # mas o servidor consegue ler

    def test_audit_records_who_and_what_without_the_value(self):
        self._put({"asaas_api_key": SANDBOX_KEY})
        audit = self.client.get(URL, headers=ADMIN).json()["audit"]
        self.assertEqual(audit[0]["key"], "asaas_api_key")
        self.assertEqual(audit[0]["action"], "alterada")
        self.assertEqual(audit[0]["actor"], "admin_api")
        self.assertIn("1111", audit[0]["detail"])
        self.assertNotIn(SANDBOX_KEY, json.dumps(audit))

    # ── precedência: painel manda no ambiente, sem reiniciar ────────────────────

    def test_panel_value_wins_over_env_and_clear_goes_back(self):
        self._put({"asaas_api_key": SANDBOX_KEY})
        self.assertEqual(self.bs.api_key, SANDBOX_KEY)
        r = self.client.delete(URL + "/asaas_api_key", headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["fields"]["asaas_api_key"]["source"], "ambiente")
        self.assertEqual(self.bs.api_key, self.settings.asaas_api_key)

    def test_webhook_token_from_panel_is_accepted_at_once_and_env_token_stops_working(self):
        new_token = "novo-token-do-painel-0123456789abcdef"
        self.assertEqual(self._put({"asaas_webhook_token": new_token}).status_code, 200)
        ok = self.client.post("/webhooks/asaas", content=b"{}", headers={"asaas-access-token": new_token})
        self.assertNotEqual(ok.status_code, 401)
        old = self.client.post("/webhooks/asaas", content=b"{}", headers={"asaas-access-token": self.settings.asaas_webhook_token})
        self.assertEqual(old.status_code, 401)

    def test_generate_token_shows_it_once_only(self):
        r = self.client.post(URL + "/webhook-token", headers=ADMIN).json()
        token = r["generated_token"]
        self.assertGreaterEqual(len(token), 24)
        self.assertEqual(self.bs.webhook_token, token)
        again = self.client.get(URL, headers=ADMIN)
        self.assertNotIn(token, again.text)
        self.assertNotIn("generated_token", again.json())

    # ── validações ──────────────────────────────────────────────────────────────

    def test_rejects_malformed_values(self):
        for body in (
            {"asaas_api_key": "chave-qualquer"},
            {"asaas_api_key": "$aact_ curta"},
            {"asaas_webhook_token": "curto"},
            {"app_base_url": "http://magicwalls.com.br"},
            {"app_base_url": "ftp://x.com"},
        ):
            r = self._put(body)
            self.assertEqual(r.status_code, 422, body)
            self.assertEqual(r.json()["code"], "INVALID_SETTING")
        self.assertEqual(self.db.get_billing_settings(), {})   # nada foi gravado

    def test_base_url_accepts_https_and_localhost_and_normalizes(self):
        r = self._put({"app_base_url": "https://www.magicwalls.com.br/"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["webhook_url"], "https://www.magicwalls.com.br/webhooks/asaas")
        self.assertEqual(self._put({"app_base_url": "http://127.0.0.1:8101"}).status_code, 200)

    def test_one_invalid_field_saves_nothing(self):
        r = self._put({"asaas_webhook_token": "token-valido-com-mais-de-24-caracteres", "app_base_url": "http://x.com"})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.db.get_billing_settings(), {})

    # ── produção exige confirmação ──────────────────────────────────────────────

    def test_production_key_requires_explicit_confirmation(self):
        r = self._put({"asaas_api_key": PROD_KEY})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "CONFIRM_PRODUCTION")
        self.assertEqual(self.db.get_billing_settings(), {})
        ok = self._put({"asaas_api_key": PROD_KEY, "confirm_production": True})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["environment"], "production")

    def test_environment_switch_warns_when_there_are_asaas_customers(self):
        self.db.upsert_user(email="c@mw.com", password="Senha!12345", plan="core", status="active",
                            expires_at="2027-01-01T00:00:00+00:00", gateway="asaas", external_sub_id="sub_x")
        r = self._put({"asaas_api_key": PROD_KEY, "confirm_production": True}).json()
        self.assertTrue(any("ambiente anterior" in w for w in r["warnings"]))

    # ── preços dos planos ───────────────────────────────────────────────────────

    def test_prices_are_saved_and_apply_without_restart(self):
        self.assertFalse(self.bs.catalog()["core"].sellable)
        r = self._put({"plans": {"core": {"price_cents": 9700, "cycle": "MONTHLY"}}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self.bs.catalog()["core"].sellable)
        self.assertEqual(r.json()["plans"]["core"]["price_cents"], 9700)
        self.assertEqual(self.app.state.billing_settings.catalog()["core"].value, 97.0)

    def test_price_limits_and_unknown_plan(self):
        for plans in (
            {"core": {"price_cents": 100}},          # R$ 1,00: abaixo do mínimo
            {"core": {"price_cents": 99999999}},     # absurdo
            {"core": {"price_cents": 97.5}},         # centavo fracionado
            {"ouro": {"price_cents": 9700}},         # plano que não existe
            {"core": {"price_cents": 9700, "cycle": "WEEKLY"}},
        ):
            r = self._put({"plans": plans})
            self.assertEqual(r.status_code, 422, plans)
        self.assertEqual(self.db.get_billing_settings(), {})

    def test_empty_price_takes_plan_off_sale_and_keeps_the_others(self):
        self._put({"plans": {"core": {"price_cents": 9700}, "pro": {"price_cents": 19700}}})
        self._put({"plans": {"core": {}}})
        cat = self.bs.catalog()
        self.assertFalse(cat["core"].sellable)
        self.assertTrue(cat["pro"].sellable)

    # ── testar conexão ──────────────────────────────────────────────────────────

    def _mock_asaas(self, status):
        def handler(request: httpx.Request) -> httpx.Response:
            self.asaas_calls.append(f"{request.method} {request.url.path}")
            return httpx.Response(status, json={"balance": 12345.67} if status == 200 else {"errors": [{"description": "x"}]})

        self.app.state.asaas_factory = lambda: AsaasClient(self.bs.api_key, transport=httpx.MockTransport(handler))

    def test_connection_test_ok_does_not_leak_balance(self):
        self._mock_asaas(200)
        r = self.client.post(URL + "/test", headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True, "environment": "sandbox"})
        self.assertEqual(self.asaas_calls, ["GET /v3/finance/balance"])
        self.assertNotIn("12345", r.text)

    def test_connection_test_rejected_key(self):
        self._mock_asaas(401)
        r = self.client.post(URL + "/test", headers=ADMIN)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["code"], "ASAAS_KEY_REJECTED")

    def test_connection_test_without_key(self):
        settings = replace(self.settings, asaas_api_key="")
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(replace(settings, db_path=os.path.join(tmp, "n.db")))
            r = TestClient(app).post(URL + "/test", headers=ADMIN)
            self.assertEqual(r.status_code, 409)
            app.state.db.close()

    # ── cifra ───────────────────────────────────────────────────────────────────

    def test_unreadable_secret_falls_back_to_env_and_is_reported(self):
        self._put({"asaas_api_key": SANDBOX_KEY})
        other = BillingSettings(self.db, replace(self.settings, jwt_secret="outro-segredo-completamente-diferente-123456"))
        self.assertEqual(other.api_key, self.settings.asaas_api_key)   # volta ao ambiente
        self.assertIn("asaas_api_key", other.view()["unreadable"])

    def test_own_settings_key_is_used_when_valid(self):
        from cryptography.fernet import Fernet

        cfg = replace(self.settings, settings_key=Fernet.generate_key().decode())
        bs = BillingSettings(self.db, cfg)
        self.assertIn("MW_SETTINGS_KEY", bs.crypto_origin)
        self.assertNotIn("derivada", bs.crypto_origin)


class ValidateTests(unittest.TestCase):
    def test_validate_normalizes_plans(self):
        out = json.loads(BillingSettings.validate("plans_json", '{"CORE": {"price_cents": 9700}}'))
        self.assertEqual(out, {"core": {"name": "CORE", "price_cents": 9700, "cycle": "MONTHLY"}})

    def test_validate_unknown_field(self):
        with self.assertRaises(SettingsError):
            BillingSettings.validate("outra_coisa", "x")


if __name__ == "__main__":
    unittest.main()


class DevKeyPersistenceTests(unittest.TestCase):
    """Em desenvolvimento o segredo de sessão muda a cada subida: o que foi salvo no painel tem que continuar legível."""

    def test_saved_secret_survives_restart_with_ephemeral_jwt_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "t.db")
            first = replace(_make_settings(db_path), jwt_secret="dev-jwt-aaaa")
            app1 = create_app(first)
            app1.state.billing_settings.save("asaas_api_key", SANDBOX_KEY, "admin@x")
            app1.state.db.close()
            second = replace(_make_settings(db_path), jwt_secret="dev-jwt-bbbb")  # outra subida, outro segredo
            app2 = create_app(second)
            try:
                self.assertEqual(app2.state.billing_settings.api_key, SANDBOX_KEY)
                self.assertEqual(app2.state.billing_settings.view()["unreadable"], [])
                self.assertFalse(os.path.exists(db_path + ".settings.key"))  # nada fora do banco
                self.assertNotIn("_dev_cipher_key", json.dumps(app2.state.billing_settings.view()))
            finally:
                app2.state.db.close()


class AppBaseUrlDefaultTests(unittest.TestCase):
    def _settings(self, env_name):
        import re as _re
        from cloud_saas.config import Settings
        src = open(os.path.join(os.path.dirname(__file__), "..", "cloud_saas", "config.py"), encoding="utf-8").read()
        required = set(_re.findall(r'_req_or_dev\("([A-Z_0-9]+)"', src))
        keep = {k: os.environ.get(k) for k in required | {"MW_ENV", "MW_APP_BASE_URL"}}
        try:
            os.environ.pop("MW_APP_BASE_URL", None)
            os.environ["MW_ENV"] = env_name
            for k in required:
                os.environ[k] = "x" * 40
            return Settings.from_env()
        finally:
            for k, v in keep.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_production_default_is_the_public_site_and_dev_stays_local(self):
        self.assertEqual(self._settings("production").app_base_url, "https://www.magicwalls.com.br")
        self.assertEqual(self._settings("development").app_base_url, "http://127.0.0.1:8101")
