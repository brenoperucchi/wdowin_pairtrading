# -*- coding: utf-8 -*-
"""Página pública de planos: endpoint sem login, preço do catálogo que cobra e contagem da Lista de Fundadores."""

from __future__ import annotations

from dataclasses import replace
import json
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from cloud_saas.app import create_app
from cloud_saas.billing.plans import FOUNDERS_LIMIT, founders_summary
from tests.test_cloud_saas import _make_settings

PLANS = {"core": {"price_cents": 9999}, "pro": {"price_cents": 19999}, "quant": {"price_cents": 29999}}


def _cust(plan="pro", status="active", gateway="asaas"):
    return {"plan": plan, "status": status, "gateway": gateway}


class FoundersSummaryTests(unittest.TestCase):
    def test_counts_only_paid_active_asaas_subscriptions(self):
        rows = [_cust(), _cust("core", "past_due"), _cust("quant"),
                _cust(status="expired"), _cust(status="cancelled"), _cust("trial"), _cust("admin"),
                _cust(gateway=""), _cust(gateway="manual"), {"plan": None, "status": None}]
        s = founders_summary(rows)
        self.assertEqual((s["limit"], s["taken"], s["remaining"], s["open"]), (100, 3, 97, True))

    def test_closes_at_the_limit_and_never_goes_over(self):
        s = founders_summary([_cust() for _ in range(130)])
        self.assertEqual((s["taken"], s["remaining"], s["open"]), (100, 0, False))

    def test_empty(self):
        self.assertEqual(founders_summary([])["remaining"], FOUNDERS_LIMIT)


class PublicPlansEndpointTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        s = replace(_make_settings(os.path.join(self._tmp.name, "t.db")), plans_json=json.dumps(PLANS))
        self.app = create_app(s)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.app.state.db.close()
        self._tmp.cleanup()

    def test_no_login_needed_and_prices_come_from_the_charging_catalog(self):
        r = self.client.get("/api/v1/public/plans")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        prices = {p["key"]: p["price_cents"] for p in body["plans"]}
        self.assertEqual(prices, {"core": 9999, "pro": 19999, "quant": 29999})
        self.assertTrue(all(p["available"] for p in body["plans"]))
        self.assertEqual(body["founders"], {"limit": 100, "taken": 0, "remaining": 100, "open": True})

    def test_unpriced_plan_is_not_available_and_has_no_price(self):
        s = replace(_make_settings(os.path.join(self._tmp.name, "u.db")), plans_json="")
        app = create_app(s)
        try:
            body = TestClient(app).get("/api/v1/public/plans").json()
            self.assertTrue(all(p["price_cents"] is None and not p["available"] for p in body["plans"]))
        finally:
            app.state.db.close()

    def test_exposes_no_customer_data(self):
        txt = self.client.get("/api/v1/public/plans").text.lower()
        for word in ("email", "user_id", "cpf", "external_sub", "token"):
            self.assertNotIn(word, txt)


if __name__ == "__main__":
    unittest.main()
