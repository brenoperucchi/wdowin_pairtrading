# -*- coding: utf-8 -*-
"""Administração de pagamentos (/admin/payments): quem paga, quem não paga e as cobranças de cada cliente.

A classificação é a regra de negócio da tela; os endpoints só a expõem para o plano admin. A Asaas é simulada
por httpx.MockTransport: nada aqui fala com a rede.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
import tempfile
import unittest

from fastapi.testclient import TestClient
import httpx

from cloud_saas.app import create_app
from cloud_saas.billing.admin_view import (
    NOT_PAYING,
    build_customer_rows,
    classify_customer,
    filter_customers,
    map_charge,
    monthly_value,
    plan_change_block,
    summarize,
)
from cloud_saas.billing.asaas import AsaasClient
from cloud_saas.billing.plans import Plan, load_catalog
from tests.test_cloud_saas import _make_settings

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
ADMIN = {"X-Admin-Key": "test-admin-api-key"}


def _iso(days: int) -> str:
    return (NOW + timedelta(days=days)).isoformat()


def _row(**kw):
    base = {"plan": "core", "status": "active", "gateway": "asaas", "external_sub_id": "sub_1", "expires_at": _iso(10), "is_blocked": 0}
    base.update(kw)
    return base


class ClassifyCustomerTests(unittest.TestCase):
    def test_active_asaas_subscription_is_paying(self):
        self.assertEqual(classify_customer(_row(), NOW), "paying")

    def test_past_due_and_expired_access_are_overdue(self):
        self.assertEqual(classify_customer(_row(status="past_due"), NOW), "overdue")
        self.assertEqual(classify_customer(_row(expires_at=_iso(-1)), NOW), "overdue")

    def test_suspended_and_cancelled(self):
        self.assertEqual(classify_customer(_row(status="suspended"), NOW), "suspended")
        self.assertEqual(classify_customer(_row(status="cancelled"), NOW), "cancelled")

    def test_blocked_wins_over_everything(self):
        self.assertEqual(classify_customer(_row(is_blocked=1), NOW), "blocked")

    def test_admin_plan_is_internal_not_paying(self):
        self.assertEqual(classify_customer(_row(plan="admin", gateway="", external_sub_id=""), NOW), "internal")

    def test_trial_running_and_expired(self):
        trial = {"plan": "trial", "status": "active", "gateway": "trial_self_serve", "external_sub_id": "", "is_blocked": 0}
        self.assertEqual(classify_customer({**trial, "expires_at": _iso(5)}, NOW), "trial")
        self.assertEqual(classify_customer({**trial, "expires_at": _iso(-2)}, NOW), "trial_expired")

    def test_manual_courtesy_plan_is_its_own_category_not_paying(self):
        row = {"plan": "pro", "status": "active", "gateway": "manual", "external_sub_id": "sub_antiga", "expires_at": _iso(10), "is_blocked": 0}
        self.assertEqual(classify_customer(row, NOW), "manual")
        self.assertEqual(classify_customer({**row, "expires_at": _iso(-1)}, NOW), "other")  # vencida: sai do plano manual

    def test_cancelled_asaas_customer_given_manual_plan_stops_counting_as_asaas(self):
        row = {"plan": "core", "status": "active", "gateway": "manual", "external_sub_id": "sub_cancelada", "expires_at": _iso(5), "is_blocked": 0}
        self.assertNotEqual(classify_customer(row, NOW), "paying")
        self.assertFalse(build_customer_rows([row], {}, NOW)[0]["has_subscription"])

    def test_plan_change_block_reasons(self):
        self.assertEqual(plan_change_block("paying"), "ASAAS_ACTIVE")
        self.assertEqual(plan_change_block("overdue"), "ASAAS_ACTIVE")  # ainda é cobrado
        self.assertEqual(plan_change_block("internal"), "ADMIN_PLAN")
        self.assertEqual(plan_change_block("blocked"), "BLOCKED")
        for free in ("trial", "trial_expired", "suspended", "cancelled", "manual", "other"):
            self.assertEqual(plan_change_block(free), "", free)

    def test_no_subscription_is_other(self):
        self.assertEqual(classify_customer({"plan": "none", "status": "", "is_blocked": 0}, NOW), "other")

    def test_trial_that_never_paid_is_not_counted_as_paying(self):
        row = {"plan": "core", "status": "active", "gateway": "", "external_sub_id": "", "trial_started_at": _iso(-3), "expires_at": _iso(3), "is_blocked": 0}
        self.assertEqual(classify_customer(row, NOW), "trial")


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.catalog = load_catalog(json.dumps({
            "core": {"price_cents": 9700, "cycle": "MONTHLY"},
            "pro": {"price_cents": 120000, "cycle": "YEARLY"},
        }))
        rows = [
            {**_row(), "user_id": 1, "email": "a@x.com", "full_name": "Ana"},
            {**_row(plan="pro"), "user_id": 2, "email": "b@x.com", "full_name": "Beto"},
            {**_row(status="past_due"), "user_id": 3, "email": "c@x.com", "full_name": "Caio"},
            {"plan": "trial", "status": "active", "gateway": "trial_self_serve", "external_sub_id": "", "expires_at": _iso(4), "is_blocked": 0, "user_id": 4, "email": "d@x.com", "full_name": "Duda"},
            {"plan": "trial", "status": "active", "gateway": "trial_self_serve", "external_sub_id": "", "expires_at": _iso(-4), "is_blocked": 0, "user_id": 5, "email": "e@x.com", "full_name": "Eva"},
        ]
        self.customers = build_customer_rows(rows, self.catalog, NOW)

    def test_counts_and_mrr(self):
        s = summarize(self.customers, [{"status": "processed"}, {"status": "failed"}, {"status": "failed"}])
        self.assertEqual(s["paying"], 2)
        self.assertEqual(s["counts"]["overdue"], 1)
        self.assertEqual(s["counts"]["trial"], 1)
        self.assertEqual(s["not_paying"], 2)  # atraso + trial vencido
        self.assertEqual(s["mrr"], 97.0 + 100.0)  # core mensal + pro anual / 12
        self.assertEqual(s["events"], {"processed": 1, "failed": 2})

    def test_not_paying_filter_groups_the_unhappy_categories(self):
        got = {c["category"] for c in filter_customers(self.customers, "not_paying")}
        self.assertTrue(got and got <= set(NOT_PAYING))

    def test_search_by_name_or_email(self):
        self.assertEqual([c["user_id"] for c in filter_customers(self.customers, "", "ana")], [1])
        self.assertEqual([c["user_id"] for c in filter_customers(self.customers, "", "c@x")], [3])

    def test_unknown_category_returns_everyone(self):
        self.assertEqual(len(filter_customers(self.customers, "banana")), 5)

    def test_plan_without_price_adds_nothing(self):
        self.assertEqual(monthly_value(Plan(key="core", name="CORE")), 0.0)
        self.assertEqual(monthly_value(None), 0.0)


class ChargeMappingTests(unittest.TestCase):
    def test_keeps_only_what_the_screen_needs(self):
        out = map_charge({"id": "pay_1", "status": "OVERDUE", "billingType": "PIX", "value": 97.0, "dueDate": "2026-11-20",
                          "invoiceUrl": "https://sandbox.asaas.com/i/1", "customer": "cus_secret", "pixTransaction": "x"})
        self.assertEqual(out["invoice_url"], "https://sandbox.asaas.com/i/1")
        self.assertEqual(out["billing_type"], "PIX")
        self.assertNotIn("customer", out)


class AdminPaymentsEndpointTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.settings = replace(
            _make_settings(os.path.join(self._tmp.name, "t.db")),
            asaas_api_key="$aact_hmlg_teste",
            plans_json=json.dumps({"core": {"price_cents": 9700, "cycle": "MONTHLY"}}),
        )
        self.app = create_app(self.settings)
        self.requests: list[str] = []

        def asaas(request: httpx.Request) -> httpx.Response:
            self.requests.append(request.url.path)
            if request.url.path == "/v3/subscriptions/sub_ok/payments":
                return httpx.Response(200, json={"data": [
                    {"id": "pay_old", "status": "RECEIVED", "billingType": "PIX", "value": 97.0, "dueDate": "2026-10-20", "invoiceUrl": "https://s/old"},
                    {"id": "pay_new", "status": "OVERDUE", "billingType": "PIX", "value": 97.0, "dueDate": "2026-11-20", "invoiceUrl": "https://s/new"},
                ]})
            return httpx.Response(500, json={})

        self.app.state.asaas_factory = lambda: AsaasClient("$aact_hmlg_teste", transport=httpx.MockTransport(asaas))
        self.client = TestClient(self.app)
        self.db = self.app.state.db
        exp = (datetime.now(timezone.utc) + timedelta(days=10)).replace(microsecond=0).isoformat()
        self.paying = self.db.upsert_user(email="pay@mw.com", password="Senha!12345", plan="core", status="active", expires_at=exp, gateway="asaas", external_sub_id="sub_ok")
        self.late = self.db.upsert_user(email="late@mw.com", password="Senha!12345", plan="core", status="past_due", expires_at=exp, gateway="asaas", external_sub_id="sub_late")
        self.free = self.db.upsert_user(email="free@mw.com", password="Senha!12345", plan="none", status="active", expires_at=exp)

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()

    def test_requires_admin(self):
        for path in ("/summary", "/customers", f"/customers/{self.paying['id']}/charges", "/events"):
            self.assertIn(self.client.get(f"/api/v1/admin/payments{path}").status_code, (401, 403), path)

    def test_summary(self):
        r = self.client.get("/api/v1/admin/payments/summary", headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["paying"], 1)
        self.assertEqual(body["counts"]["overdue"], 1)
        self.assertEqual(body["mrr"], 97.0)
        self.assertIs(body["sandbox"], True)

    def test_customers_filter_and_search(self):
        r = self.client.get("/api/v1/admin/payments/customers", params={"category": "overdue"}, headers=ADMIN).json()
        self.assertEqual([c["email"] for c in r["customers"]], ["late@mw.com"])
        r = self.client.get("/api/v1/admin/payments/customers", params={"q": "FREE"}, headers=ADMIN).json()
        self.assertEqual([c["email"] for c in r["customers"]], ["free@mw.com"])
        self.assertNotIn("password_hash", json.dumps(r))

    def test_charges_come_from_asaas_newest_first_with_link(self):
        r = self.client.get(f"/api/v1/admin/payments/customers/{self.paying['id']}/charges", headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        charges = r.json()["charges"]
        self.assertEqual([c["id"] for c in charges], ["pay_new", "pay_old"])
        self.assertEqual(charges[0]["invoice_url"], "https://s/new")

    def test_charges_without_subscription_does_not_call_asaas(self):
        r = self.client.get(f"/api/v1/admin/payments/customers/{self.free['id']}/charges", headers=ADMIN)
        self.assertEqual((r.status_code, r.json()["charges"]), (200, []))
        self.assertEqual(self.requests, [])

    def test_charges_asaas_failure_is_reported_not_crashed(self):
        r = self.client.get(f"/api/v1/admin/payments/customers/{self.late['id']}/charges", headers=ADMIN)
        self.assertEqual(r.status_code, 502)

    def test_charges_unknown_user_is_404(self):
        self.assertEqual(self.client.get("/api/v1/admin/payments/customers/99999/charges", headers=ADMIN).status_code, 404)

    def test_events_identify_the_customer_by_reference_then_by_subscription(self):
        by_ref = {"id": "evt_ref", "event": "PAYMENT_RECEIVED", "payment": {"id": "pay_a", "value": 97.0, "billingType": "PIX", "status": "RECEIVED",
                  "subscription": "sub_other", "externalReference": f"mw:{self.late['id']}:core"}}
        by_sub = {"id": "evt_sub", "event": "PAYMENT_CREATED", "payment": {"id": "pay_b", "value": 97.0, "billingType": "PIX", "status": "PENDING",
                  "subscription": "sub_ok", "externalReference": ""}}
        orphan = {"id": "evt_none", "event": "PAYMENT_CREATED", "payment": {"id": "pay_c", "subscription": "sub_unknown", "externalReference": "mw:0:core:probe"}}
        for p in (by_ref, by_sub, orphan):
            self.db.claim_billing_event("asaas", p["id"], p["event"], p)
            self.db.finish_billing_event("asaas", p["id"], "skipped", "x")
        events = {e["event_id"]: e for e in self.client.get("/api/v1/admin/payments/events", headers=ADMIN).json()["events"]}
        self.assertEqual(events["evt_ref"]["user"]["email"], "late@mw.com")      # a referência vence o id da assinatura
        self.assertEqual(events["evt_ref"]["user"]["matched_by"], "reference")
        self.assertEqual(events["evt_sub"]["user"]["email"], "pay@mw.com")
        self.assertEqual(events["evt_sub"]["user"]["matched_by"], "subscription")
        self.assertIsNone(events["evt_none"]["user"])
        self.assertEqual(events["evt_sub"]["payment"], {"id": "pay_b", "value": 97.0, "billing_type": "PIX", "due_date": None, "status": "PENDING"})
        self.assertNotIn("payload", events["evt_ref"])

    def test_events_filtered_by_user(self):
        for evt_id, ref in (("e1", f"mw:{self.paying['id']}:core"), ("e2", f"mw:{self.late['id']}:core"), ("e3", f"mw:{self.paying['id']}:core")):
            p = {"id": evt_id, "event": "PAYMENT_CREATED", "payment": {"id": "p" + evt_id, "externalReference": ref}}
            self.db.claim_billing_event("asaas", evt_id, p["event"], p)
        r = self.client.get("/api/v1/admin/payments/events", params={"user_id": self.paying["id"]}, headers=ADMIN).json()
        self.assertEqual(sorted(e["event_id"] for e in r["events"]), ["e1", "e3"])

    def test_event_reference_of_a_deleted_user_does_not_attribute_to_anyone(self):
        p = {"id": "e9", "event": "PAYMENT_CREATED", "payment": {"id": "p9", "externalReference": "mw:99999:core"}}
        self.db.claim_billing_event("asaas", "e9", p["event"], p)
        e = self.client.get("/api/v1/admin/payments/events", headers=ADMIN).json()["events"][0]
        self.assertIsNone(e["user"])

    # ── mudança manual de plano (tela de Logins) ──
    def _plan(self, user, plan="pro", days=30, **kw):
        return self.client.post(f"/api/v1/admin/users/{user['id']}/plan", json={"plan": plan, "days": days, **kw}, headers=ADMIN)

    def test_change_plan_requires_admin(self):
        r = self.client.post(f"/api/v1/admin/users/{self.free['id']}/plan", json={"plan": "pro"})
        self.assertIn(r.status_code, (401, 403))
        self.assertEqual(self.db.get_user_by_id(self.free["id"])["plan"], "none")

    def test_change_plan_of_a_non_asaas_user_sets_manual_plan_and_audits(self):
        r = self._plan(self.free, "pro", 20, reason="cortesia para parceiro")
        self.assertEqual(r.status_code, 200, r.text)
        u = self.db.get_user_by_id(self.free["id"])
        self.assertEqual((u["plan"], u["status"], u["gateway"]), ("pro", "active", "manual"))
        left = (datetime.fromisoformat(u["expires_at"]) - datetime.now(timezone.utc)).days
        self.assertIn(left, (19, 20))
        audit = self.db.get_last_audit_event(self.free["id"], "ADMIN_CHANGE_PLAN")
        self.assertEqual(audit["details"]["from"]["plan"], "none")
        self.assertEqual(audit["details"]["to"]["plan"], "pro")
        self.assertEqual(audit["details"]["reason"], "cortesia para parceiro")
        cat = {c["email"]: c["category"] for c in self.client.get("/api/v1/admin/payments/customers", headers=ADMIN).json()["customers"]}
        self.assertEqual(cat["free@mw.com"], "manual")
        self.assertEqual(self.client.get("/api/v1/admin/payments/summary", headers=ADMIN).json()["paying"], 1)  # cortesia não conta como pagante

    def test_change_plan_is_refused_for_active_asaas_customers_and_changes_nothing(self):
        for user in (self.paying, self.late):
            before = self.db.get_user_by_id(user["id"])
            r = self._plan(user, "quant")
            self.assertEqual(r.status_code, 409, user["email"])
            self.assertEqual(r.json()["code"] if "code" in r.json() else r.json()["detail"]["code"], "PLAN_MANAGED_BY_ASAAS")
            after = self.db.get_user_by_id(user["id"])
            self.assertEqual((after["plan"], after["status"], after["gateway"]), (before["plan"], before["status"], before["gateway"]))
            self.assertIsNone(self.db.get_last_audit_event(user["id"], "ADMIN_CHANGE_PLAN"))

    def test_change_plan_rejects_admin_plan_unknown_plan_blocked_and_admin_target(self):
        self.assertEqual(self._plan(self.free, "admin").status_code, 400)
        self.assertEqual(self._plan(self.free, "inexistente").status_code, 400)
        self.assertEqual(self.client.post("/api/v1/admin/users/999999/plan", json={"plan": "pro"}, headers=ADMIN).status_code, 404)
        boss = self.db.upsert_user(email="boss@mw.com", password="Senha!12345", plan="admin", status="active")
        self.assertEqual(self._plan(boss, "core").status_code, 409)
        self.assertEqual(self.db.get_user_by_id(boss["id"])["plan"], "admin")
        bad = self.db.upsert_user(email="bad@mw.com", password="Senha!12345", plan="core", status="blocked")
        self.assertEqual(self._plan(bad, "pro").status_code, 409)
        self.assertEqual(self.db.get_user_by_id(bad["id"])["status"], "blocked")  # a mudança nunca desbloqueia

    def test_change_plan_days_are_clamped(self):
        self._plan(self.free, "core", 99999)
        u = self.db.get_user_by_id(self.free["id"])
        self.assertLessEqual((datetime.fromisoformat(u["expires_at"]) - datetime.now(timezone.utc)).days, 365)

    def test_overview_users_carry_payment_status_and_lock_reason(self):
        users = {u["email"]: u for u in self.client.get("/api/v1/admin/overview", headers=ADMIN).json()["users"]}
        self.assertEqual(users["pay@mw.com"]["payment_category"], "paying")
        self.assertEqual(users["pay@mw.com"]["plan_change_block"], "ASAAS_ACTIVE")
        self.assertEqual(users["free@mw.com"]["payment_category"], "other")
        self.assertEqual(users["free@mw.com"]["plan_change_block"], "")

    def test_events_lists_failed_without_payload(self):
        self.db.claim_billing_event("asaas", "evt_1", "PAYMENT_RECEIVED", {"secret": "x"})
        self.db.finish_billing_event("asaas", "evt_1", "failed", "boom")
        self.db.claim_billing_event("asaas", "evt_2", "PAYMENT_CREATED", {})
        self.db.finish_billing_event("asaas", "evt_2", "skipped", "sem efeito")
        r = self.client.get("/api/v1/admin/payments/events", params={"status": "failed"}, headers=ADMIN).json()
        self.assertEqual([e["event_id"] for e in r["events"]], ["evt_1"])
        self.assertNotIn("payload", r["events"][0])
        self.assertEqual(len(self.client.get("/api/v1/admin/payments/events", headers=ADMIN).json()["events"]), 2)


if __name__ == "__main__":
    unittest.main()
