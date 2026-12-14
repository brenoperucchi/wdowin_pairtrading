# -*- coding: utf-8 -*-
"""Cadastro do wizard de assinatura (POST /auth/signup): nunca quebra a compra e nasce sem acesso."""

from __future__ import annotations

from dataclasses import replace
import json
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from cloud_saas.app import create_app
from tests.test_cloud_saas import _make_settings

BODY = {
    "full_name": "Fulano de Tal", "email": "fulano@exemplo.com.br", "phone": "(11) 98765-4321",
    "password": "senha-forte-123", "accept_terms": True, "plan": "pro",
}
PLANS = json.dumps({"pro": {"price_cents": 19999}})


class SignupTests(unittest.TestCase):
    def _app(self, **over):
        self._tmp = tempfile.TemporaryDirectory()
        s = replace(_make_settings(os.path.join(self._tmp.name, "t.db")), plans_json=PLANS, **over)
        self.app = create_app(s)
        self.client = TestClient(self.app)
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.app.state.db.close)
        return self.app

    def _signup(self, **over):
        return self.client.post("/auth/signup", json={**BODY, **over})

    def test_creates_account_without_access_and_can_open_billing(self):
        self._app()
        r = self._signup()
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertTrue(j["access_token"])
        self.assertEqual(j["restricted"], "TRIAL_EXPIRED")
        h = {"Authorization": f"Bearer {j['access_token']}"}
        plans = self.client.get("/api/v1/billing/plans", headers=h)
        self.assertEqual(plans.status_code, 200)
        self.assertTrue(any(p["available"] for p in plans.json()["plans"]))
        # sem acesso aos dados dos gráficos até pagar
        self.assertIn(self.client.get("/api/di-regime", headers=h).status_code, (401, 402, 403))

    def test_login_of_that_account_is_restricted_too(self):
        self._app()
        self._signup()
        r = self.client.post("/auth/login", json={"email": BODY["email"], "password": BODY["password"], "device_fp": "x"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["restricted"], "TRIAL_EXPIRED")

    def test_never_blocked_by_trial_mode_or_capacity(self):
        for over in ({"trial_mode": "paused"}, {"trial_mode": "invite_only"}, {"trial_max_active": 1}):
            with self.subTest(over=over):
                self._app(**over)
                self.assertEqual(self._signup().status_code, 200)
                self.assertEqual(self._signup(email="outro@exemplo.com.br", phone="(11) 97654-3210").status_code, 200)

    def test_optional_free_days_open_access(self):
        self._app(signup_trial_days=5)
        j = self._signup().json()
        self.assertNotIn("restricted", j)

    def test_duplicate_email_or_phone_is_a_clear_409(self):
        self._app()
        self.assertEqual(self._signup().status_code, 200)
        r = self._signup()
        self.assertEqual((r.status_code, r.json()["code"]), (409, "ACCOUNT_EXISTS"))
        r = self._signup(email="novo@exemplo.com.br")  # e-mail novo, mesmo WhatsApp
        self.assertEqual((r.status_code, r.json()["code"]), (409, "PHONE_IN_USE"))

    def test_validations(self):
        self._app()
        cases = {
            "INVALID_NAME": {"full_name": "Fu"}, "INVALID_EMAIL": {"email": "nao-e-email"},
            "INVALID_PHONE": {"phone": "123"}, "WEAK_PASSWORD": {"password": "curta"},
            "TERMS_REQUIRED": {"accept_terms": False},
        }
        for code, over in cases.items():
            r = self._signup(**over)
            self.assertEqual((r.status_code, r.json()["code"]), (400, code), code)

    def test_unknown_plan_intent_is_ignored_not_fatal(self):
        self._app()
        self.assertEqual(self._signup(plan="inexistente").status_code, 200)

    def test_rate_limited_per_ip(self):
        self._app()
        codes = [self._signup(email=f"u{i}@exemplo.com.br", phone=f"(11) 9{8000+i}-{1000+i}").status_code for i in range(18)]
        self.assertIn(429, codes)


if __name__ == "__main__":
    unittest.main()
