# -*- coding: utf-8 -*-
"""Admin > Planos: catálogo no banco (preço, textos da vitrine, destaque, promoção) e reflexo na vitrine pública e no checkout."""

from __future__ import annotations

from dataclasses import replace
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from cloud_saas.app import create_app
from tests.test_cloud_saas import _make_settings

ADMIN = {"X-Admin-Key": "test-admin-api-key"}
URL = "/api/v1/admin/billing/plans"


class AdminPlansTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.app = create_app(replace(_make_settings(os.path.join(self._tmp.name, "t.db")), asaas_api_key="$aact_hmlg_x"))
        self.client = TestClient(self.app)
        self.db = self.app.state.db

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()

    def _put(self, key, body):
        return self.client.put(f"{URL}/{key}", json=body, headers=ADMIN)

    def _plan(self, key):
        return next(p for p in self.client.get(URL, headers=ADMIN).json()["plans"] if p["key"] == key)

    def test_requires_admin(self):
        self.assertEqual(self.client.get(URL).status_code, 401)
        self.assertEqual(self.client.put(f"{URL}/core", json={"enabled": False}).status_code, 401)
        self.assertEqual(self.client.delete(f"{URL}/core").status_code, 401)

    def test_lists_the_three_plans_off_sale_by_default(self):
        r = self.client.get(URL, headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([p["key"] for p in r.json()["plans"]], ["core", "pro", "quant"])
        self.assertFalse(any(p["sellable"] for p in r.json()["plans"]))
        self.assertEqual(r.json()["founders"]["limit"], 100)

    def _login_access(self, email, plan):
        self.db.upsert_user(email=email, password="Senha!12345", plan=plan, status="active",
                            expires_at="2099-01-01T00:00:00+00:00", terms_version="2026.11")
        tok = self.client.post("/auth/login", json={"email": email, "password": "Senha!12345", "device_fp": "fp-" + email}).json()["access_token"]
        r = self.client.get("/auth/me", headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["user"]["access"]

    ALL = ["cockpit", "xray", "stat_arb", "radar", "matador"]

    def test_recursos_padrao_por_plano_e_admin_tem_todos(self):
        body = self.client.get(URL, headers=ADMIN).json()
        self.assertEqual([o["key"] for o in body["access_options"]], self.ALL)
        self.assertEqual({p["key"]: p["access"] for p in body["plans"]}, {"core": ["radar"], "pro": ["radar"], "quant": self.ALL})
        self.assertEqual(self._login_access("admin@mw.com", "admin"), self.ALL)
        self.assertEqual(self._login_access("quant@mw.com", "quant"), self.ALL)
        self.assertEqual(self._login_access("pro@mw.com", "pro"), ["radar"])
        self.assertEqual(self._login_access("trial@mw.com", "trial"), ["radar"])

    def test_vitrine_publica_lista_os_recursos_marcados_no_plano(self):
        self.assertEqual(self._put("pro", {"access": ["xray", "matador"]}).status_code, 200)
        pro = next(p for p in self.client.get("/api/v1/public/plans").json()["plans"] if p["key"] == "pro")
        self.assertEqual(pro["access"], ["Raio-X", "Matador"])

    def test_cada_recurso_liga_e_desliga_por_plano_e_vale_na_hora(self):
        self.assertEqual(self._put("pro", {"access": ["raio_x_errado"]}).status_code, 422)
        self.assertEqual(self._put("pro", {"access": ["matador", "xray"]}).status_code, 200)
        self.assertEqual(self._put("quant", {"access": []}).status_code, 200)
        self.assertEqual(self._plan("pro")["access"], ["xray", "matador"])  # na ordem do painel
        self.assertEqual(self._plan("quant")["access"], [])                  # lista vazia vale: so o grafico de Walls
        self.assertEqual(self._login_access("pro@mw.com", "pro"), ["xray", "matador"])
        self.assertEqual(self._login_access("quant@mw.com", "quant"), [])
        self.assertEqual(self._plan("core")["access"], ["radar"])            # os outros planos nao mudam
        self.assertEqual(self._login_access("admin@mw.com", "admin"), self.ALL)  # admin nao depende da configuracao

    def test_edit_price_and_copy_reaches_public_page_and_checkout_catalog(self):
        r = self._put("core", {"price_cents": 9999, "tagline": "O gráfico do dia", "features": ["Walls de WIN e WDO", "Radar de opções"],
                               "highlight": True, "promo_label": "Black Friday"})
        self.assertEqual(r.status_code, 200, r.text)
        pub = {p["key"]: p for p in self.client.get("/api/v1/public/plans").json()["plans"]}
        self.assertEqual((pub["core"]["price_cents"], pub["core"]["available"]), (9999, True))
        self.assertEqual(pub["core"]["tagline"], "O gráfico do dia")
        self.assertEqual(pub["core"]["features"], ["Walls de WIN e WDO", "Radar de opções"])
        self.assertEqual((pub["core"]["highlight"], pub["core"]["promo_label"]), (True, "Black Friday"))
        self.assertEqual(self.app.state.billing_settings.catalog()["core"].value, 99.99)

    def test_partial_edit_keeps_the_other_fields(self):
        self._put("pro", {"price_cents": 19999, "tagline": "Terminal completo"})
        self._put("pro", {"promo_label": "Lançamento"})
        p = self._plan("pro")
        self.assertEqual((p["price_cents"], p["tagline"], p["promo_label"]), (19999, "Terminal completo", "Lançamento"))

    def test_disable_takes_plan_off_sale_but_keeps_price(self):
        self._put("core", {"price_cents": 9999})
        self.assertTrue(self._plan("core")["sellable"])
        self._put("core", {"enabled": False})
        p = self._plan("core")
        self.assertEqual((p["sellable"], p["enabled"], p["price_cents"]), (False, False, 9999))
        pub = {x["key"]: x for x in self.client.get("/api/v1/public/plans").json()["plans"]}
        self.assertFalse(pub["core"]["available"])
        self._put("core", {"enabled": True})
        self.assertTrue(self._plan("core")["sellable"])

    def test_only_one_plan_is_highlighted(self):
        self._put("core", {"price_cents": 9999, "highlight": True})
        self._put("pro", {"price_cents": 19999, "highlight": True})
        self.assertEqual({p["key"]: p["highlight"] for p in self.client.get(URL, headers=ADMIN).json()["plans"]},
                         {"core": False, "pro": True, "quant": False})

    def test_remove_resets_the_plan_and_leaves_the_others(self):
        self._put("core", {"price_cents": 9999, "tagline": "x"})
        self._put("pro", {"price_cents": 19999})
        self.assertEqual(self.client.delete(f"{URL}/core", headers=ADMIN).status_code, 200)
        core = self._plan("core")
        self.assertEqual((core["sellable"], core["price_cents"], core["tagline"]), (False, None, ""))
        self.assertTrue(self._plan("pro")["sellable"])

    def test_clearing_the_price_takes_plan_off_sale(self):
        self._put("core", {"price_cents": 9999})
        self._put("core", {"price_cents": None})
        self.assertFalse(self._plan("core")["sellable"])

    def test_validation(self):
        bad = [
            ("core", {"price_cents": 100}), ("core", {"price_cents": 99999999}), ("core", {"cycle": "WEEKLY"}),
            ("core", {"tagline": "x" * 121}), ("core", {"features": ["a"] * 9}), ("core", {"features": ["x" * 121]}),
            ("core", {"promo_label": "x" * 31}), ("ouro", {"price_cents": 9999}),
        ]
        for key, body in bad:
            with self.subTest(key=key, body=body):
                self.assertEqual(self._put(key, body).status_code, 422)
        self.assertEqual(self._put("core", {}).status_code, 422)
        self.assertFalse(any(p["sellable"] for p in self.client.get(URL, headers=ADMIN).json()["plans"]))

    def test_changes_are_audited(self):
        self._put("core", {"price_cents": 9999})
        audit = self.client.get(URL, headers=ADMIN).json()["audit"]
        self.assertTrue(audit and audit[0]["key"] == "plans_json")

    def test_old_asaas_screen_endpoint_still_saves_prices(self):
        r = self.client.put("/api/v1/admin/billing/asaas", json={"plans": {"core": {"price_cents": 9700}}}, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._plan("core")["price_cents"], 9700)
        self._put("core", {"tagline": "mantém"})
        self.assertEqual(self._plan("core")["tagline"], "mantém")

    # ── teste grátis (dias) ──
    def _trial_put(self, days):
        return self.client.put("/api/v1/admin/billing/trial-days", json={"days": days}, headers=ADMIN)

    def test_trial_days_is_set_in_the_panel_and_drives_the_public_trial(self):
        r = self.client.get(URL, headers=ADMIN)
        self.assertEqual(r.json()["trial_days"], 15)          # sem valor no painel vale o ambiente
        self.assertEqual(self._trial_put(7).status_code, 200)
        self.assertEqual(self.client.get(URL, headers=ADMIN).json()["trial_days"], 7)
        self.assertEqual(self.client.get("/api/v1/public/trial-config").json()["trial_days"], 7)
        reg = self.client.post("/auth/trial/register", headers={"X-Forwarded-For": "200.10.10.9"}, json={
            "full_name": "Trader Teste", "email": "t7@gmail.com", "phone": "(11) 98765-4321", "password": "StrongPassword!123",
            "accept_terms": True, "terms_version": self.app.state.settings.terms_version if hasattr(self.app.state, "settings") else "2026.11",
            "device_fp": "fp-7",
        })
        self.assertEqual(reg.status_code, 200, reg.text)
        self.assertEqual(reg.json()["user"]["trial_days_left"], 7)

    def test_trial_days_limits_and_audit(self):
        for bad in (0, -1, 31, 500):
            with self.subTest(days=bad):
                self.assertEqual(self._trial_put(bad).status_code, 422)
        self.assertEqual(self.client.put("/api/v1/admin/billing/trial-days", json={"days": "x"}, headers=ADMIN).status_code, 422)
        self.assertEqual(self.client.put("/api/v1/admin/billing/trial-days", json={"days": 7}).status_code, 401)
        self._trial_put(10)
        audit = self.client.get(URL, headers=ADMIN).json()["audit"]
        self.assertTrue(any(a["key"] == "trial_days" for a in audit))


if __name__ == "__main__":
    unittest.main()

