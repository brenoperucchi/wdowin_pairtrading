# -*- coding: utf-8 -*-
"""Módulo de pagamento: catálogo de planos, cliente da Asaas e webhook idempotente.

A Asaas pausa a fila de webhooks depois de 15 respostas não-2xx seguidas e reenvia eventos
(CONFIRMED e RECEIVED chegam para o mesmo pagamento). Estes testes garantem que o endpoint
autentica, ignora repetição, nunca devolve erro depois de autenticado e não mexe em quem não é assinante.
Nada aqui fala com a rede: a Asaas é simulada por httpx.MockTransport.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx

from cloud_saas.app import create_app
from cloud_saas.billing.asaas import (
    AsaasAuthError,
    AsaasClient,
    AsaasNotFoundError,
    AsaasValidationError,
    is_sandbox_key,
    make_external_reference,
    parse_asaas_event,
    parse_external_reference,
)
from cloud_saas.billing.plans import load_catalog
from cloud_saas.database import SupabaseRestDatabase
from tests.test_cloud_saas import _make_settings

TOKEN = "tok-asaas-webhook-teste"


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def _event(event, user_id, plan="core", payment="pay_1", evt_id="evt_1", sub="sub_1"):
    return {
        "id": evt_id,
        "event": event,
        "payment": {
            "id": payment,
            "subscription": sub,
            "status": "RECEIVED",
            "externalReference": make_external_reference(user_id, plan) if user_id is not None else "",
        },
    }


class PlanCatalogTests(unittest.TestCase):
    def test_default_plans_have_no_price_and_cannot_be_sold(self):
        cat = load_catalog("")
        self.assertEqual(set(cat), {"core", "pro", "quant"})
        self.assertFalse(any(p.sellable for p in cat.values()))

    def test_price_comes_from_config(self):
        cat = load_catalog(json.dumps({"core": {"name": "CORE", "price_cents": 9700, "cycle": "MONTHLY"}}))
        self.assertTrue(cat["core"].sellable)
        self.assertEqual(cat["core"].value, 97.0)
        self.assertEqual(cat["core"].days, 30)
        self.assertFalse(cat["pro"].sellable)

    def test_yearly_cycle_and_bad_values_are_handled(self):
        cat = load_catalog(json.dumps({"pro": {"price_cents": 269700, "cycle": "yearly"}, "core": {"price_cents": -5}, "x": {}}))
        self.assertEqual(cat["pro"].days, 365)
        self.assertFalse(cat["core"].sellable)
        self.assertNotIn("x", cat)
        self.assertEqual(set(load_catalog("isso nao e json")), {"core", "pro", "quant"})


class AsaasClientTests(unittest.TestCase):
    def _client(self, handler, key="$aact_hmlg_000abc"):
        return AsaasClient(key, transport=httpx.MockTransport(handler))

    def test_sandbox_is_detected_from_the_key(self):
        self.assertTrue(is_sandbox_key("$aact_hmlg_000abc"))
        self.assertFalse(is_sandbox_key("$aact_prod_000abc"))
        self.assertTrue(self._client(lambda r: httpx.Response(200, json={})).sandbox)

    def test_production_refuses_a_non_production_key(self):
        with self.assertRaises(AsaasAuthError):
            AsaasClient("$aact_hmlg_000abc", sandbox=False)

    def test_missing_key_is_an_error(self):
        with self.assertRaises(AsaasAuthError):
            AsaasClient("")

    def test_request_uses_sandbox_url_and_access_token_header(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["token"] = request.headers.get("access_token")
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"id": "cus_1"})

        c = self._client(handler)
        out = c.create_customer("Ana", "ana@x.com", "12345678909", phone="11999990000", external_reference="mw:7:core")
        self.assertEqual(out["id"], "cus_1")
        self.assertEqual(seen["url"], "https://api-sandbox.asaas.com/v3/customers")
        self.assertEqual(seen["token"], "$aact_hmlg_000abc")
        self.assertEqual(seen["body"]["cpfCnpj"], "12345678909")
        self.assertEqual(seen["body"]["externalReference"], "mw:7:core")

    def test_create_subscription_body(self):
        seen = {}

        def handler(request):
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"id": "sub_1"})

        self._client(handler).create_subscription("cus_1", "PIX", 97.0, "2026-12-05", "MONTHLY", "Magic Walls CORE", "mw:7:core")
        self.assertEqual(
            seen["body"],
            {
                "customer": "cus_1",
                "billingType": "PIX",
                "value": 97.0,
                "nextDueDate": "2026-12-05",
                "cycle": "MONTHLY",
                "description": "Magic Walls CORE",
                "externalReference": "mw:7:core",
            },
        )

    def test_http_errors_become_typed_exceptions(self):
        with self.assertRaises(AsaasAuthError):
            self._client(lambda r: httpx.Response(401, json={})).get_payment("pay_1")
        with self.assertRaises(AsaasNotFoundError):
            self._client(lambda r: httpx.Response(404, json={"errors": [{"description": "nada"}]})).get_payment("pay_1")
        with self.assertRaises(AsaasValidationError) as cm:
            self._client(lambda r: httpx.Response(400, json={"errors": [{"description": "CPF inválido"}]})).create_customer("A", "a@x.com", "1")
        self.assertIn("CPF inválido", str(cm.exception))

    def test_list_subscription_payments_returns_data(self):
        c = self._client(lambda r: httpx.Response(200, json={"data": [{"id": "pay_1"}, {"id": "pay_2"}]}))
        self.assertEqual([p["id"] for p in c.list_subscription_payments("sub_1")], ["pay_1", "pay_2"])


class AsaasEventParsingTests(unittest.TestCase):
    def test_confirmed_and_received_share_a_dedupe_key(self):
        a = parse_asaas_event(_event("PAYMENT_CONFIRMED", 7, evt_id="evt_a"))
        b = parse_asaas_event(_event("PAYMENT_RECEIVED", 7, evt_id="evt_b"))
        self.assertEqual(a.action, "paid")
        self.assertEqual(a.dedupe_key, b.dedupe_key)

    def test_actions_by_event(self):
        for name, action in [
            ("PAYMENT_OVERDUE", "past_due"),
            ("PAYMENT_REFUNDED", "refunded"),
            ("PAYMENT_CHARGEBACK_REQUESTED", "chargeback"),
            ("SUBSCRIPTION_DELETED", "canceled"),
            ("PAYMENT_CREATED", "ignored"),
            ("PAYMENT_DELETED", "ignored"),
            ("", "ignored"),
        ]:
            self.assertEqual(parse_asaas_event(_event(name, 7)).action, action, name)

    def test_external_reference_roundtrip(self):
        self.assertEqual(parse_external_reference(make_external_reference(42, "PRO")), (42, "pro"))
        for bad in ("", "mw:x:core", "abc:1:core", "mw:1", "mw:1:core:extra"):
            self.assertIsNone(parse_external_reference(bad), bad)


class AsaasWebhookTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.settings = replace(
            _make_settings(os.path.join(self._tmp.name, "t.db")),
            asaas_webhook_token=TOKEN, asaas_api_key="$aact_hmlg_teste",
        )
        self.app = create_app(self.settings)
        self.cancelled: list[str] = []
        self.cancel_status = 200

        def asaas(request: httpx.Request) -> httpx.Response:
            if request.method == "DELETE" and request.url.path.startswith("/v3/subscriptions/"):
                self.cancelled.append(request.url.path.rsplit("/", 1)[1])
                return httpx.Response(self.cancel_status, json={})
            return httpx.Response(404, json={})

        self.app.state.asaas_factory = lambda: AsaasClient("$aact_hmlg_teste", transport=httpx.MockTransport(asaas))
        self.alerts: list[str] = []
        self._alert_patch = patch("cloud_saas.app.notify_admin_telegram", lambda *a, **k: self.alerts.append(a[2]))
        self._alert_patch.start()
        self.client = TestClient(self.app)
        self.db = self.app.state.db
        self.headers = {"asaas-access-token": TOKEN}

    def tearDown(self):
        self._alert_patch.stop()
        self.db.close()
        self._tmp.cleanup()

    def _user(self, email="u@mw.com", plan="trial", status="active", days=10, sub=""):
        exp = _iso(datetime.now(timezone.utc) + timedelta(days=days))
        return self.db.upsert_user(
            email=email, password="Senha!12345", plan=plan, status=status, expires_at=exp,
            gateway="asaas" if sub else "", external_sub_id=sub,
        )

    def _post(self, payload, headers=None):
        return self.client.post("/webhooks/asaas", json=payload, headers=self.headers if headers is None else headers)

    def _row(self, key):
        row = self.db._conn.execute("SELECT status, detail FROM billing_events WHERE source='asaas' AND event_id=?", (key,)).fetchone()
        return dict(row) if row else None

    def _expires(self, user_id):
        return datetime.fromisoformat(self.db.get_user_by_id(user_id)["expires_at"])

    # ── autenticação ──
    def test_wrong_or_missing_token_is_rejected(self):
        u = self._user()
        self.assertEqual(self._post(_event("PAYMENT_CONFIRMED", u["id"]), headers={}).status_code, 401)
        self.assertEqual(self._post(_event("PAYMENT_CONFIRMED", u["id"]), headers={"asaas-access-token": "errado"}).status_code, 401)
        self.assertEqual(self.db.get_user_by_id(u["id"])["plan"], "trial")

    def test_endpoint_is_closed_when_no_token_is_configured(self):
        app = create_app(replace(self.settings, asaas_webhook_token=""))
        try:
            r = TestClient(app).post("/webhooks/asaas", json={}, headers={"asaas-access-token": ""})
            self.assertEqual(r.status_code, 401)
        finally:
            app.state.db.close()

    # ── ativação e renovação ──
    def test_paid_event_promotes_trial_user_for_one_cycle(self):
        u = self._user(plan="trial", days=3)
        r = self._post(_event("PAYMENT_CONFIRMED", u["id"], plan="pro"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["action"], "processed")
        after = self.db.get_user_by_id(u["id"])
        self.assertEqual((after["plan"], after["status"]), ("pro", "active"))
        left = self._expires(u["id"]) - datetime.now(timezone.utc)
        self.assertTrue(timedelta(days=29, hours=23) < left <= timedelta(days=30), left)  # trial sobrando não soma

    def test_confirmed_then_received_for_same_payment_extends_only_once(self):
        u = self._user(plan="trial")
        self._post(_event("PAYMENT_CONFIRMED", u["id"], evt_id="evt_a"))
        first = self._expires(u["id"])
        r = self._post(_event("PAYMENT_RECEIVED", u["id"], evt_id="evt_b"))
        self.assertEqual(r.json()["action"], "duplicate")
        self.assertEqual(self._expires(u["id"]), first)

    def test_exact_same_event_twice_is_ignored(self):
        u = self._user(plan="trial")
        self.assertEqual(self._post(_event("PAYMENT_OVERDUE", u["id"], evt_id="evt_z")).json()["action"], "skipped")
        self.assertEqual(self._post(_event("PAYMENT_OVERDUE", u["id"], evt_id="evt_z")).json()["action"], "duplicate")

    def test_early_renewal_adds_to_the_remaining_time(self):
        u = self._user(plan="core", days=10)
        self._post(_event("PAYMENT_RECEIVED", u["id"], plan="core", payment="pay_2"))
        left = self._expires(u["id"]) - datetime.now(timezone.utc)
        self.assertTrue(timedelta(days=39, hours=23) < left <= timedelta(days=40), left)

    # ── atraso, cancelamento e quem não é assinante ──
    def test_overdue_puts_a_paying_user_in_grace(self):
        u = self._user(plan="core", days=5)
        self._post(_event("PAYMENT_OVERDUE", u["id"]))
        after = self.db.get_user_by_id(u["id"])
        self.assertEqual((after["plan"], after["status"]), ("core", "past_due"))
        self.assertTrue(self._expires(u["id"]) - datetime.now(timezone.utc) <= timedelta(days=3))

    def test_refund_and_chargeback_suspend_a_paying_user(self):
        for name in ("PAYMENT_REFUNDED", "PAYMENT_CHARGEBACK_REQUESTED"):
            u = self._user(email=f"{name.lower()}@mw.com", plan="pro")
            self._post(_event(name, u["id"], plan="pro", evt_id=f"evt_{name}"))
            self.assertEqual(self.db.get_user_by_id(u["id"])["status"], "suspended", name)

    def test_subscription_deleted_keeps_the_paid_access_until_the_cycle_ends(self):
        u = self._user(plan="pro", days=20)
        before = self.db.get_user_by_id(u["id"])
        r = self._post(_event("SUBSCRIPTION_DELETED", u["id"], plan="pro", evt_id="evt_del"))
        self.assertEqual(r.json()["action"], "skipped")
        after = self.db.get_user_by_id(u["id"])
        self.assertEqual((after["plan"], after["status"], after["expires_at"]), (before["plan"], before["status"], before["expires_at"]))

    def test_overdue_or_cancel_never_touch_a_trial_user(self):
        u = self._user(plan="trial", days=8)
        before = self.db.get_user_by_id(u["id"])
        for name in ("PAYMENT_OVERDUE", "PAYMENT_REFUNDED", "SUBSCRIPTION_DELETED"):
            r = self._post(_event(name, u["id"], evt_id=f"evt_{name}"))
            self.assertEqual(r.json()["action"], "skipped", name)
        after = self.db.get_user_by_id(u["id"])
        self.assertEqual((after["plan"], after["status"], after["expires_at"]), (before["plan"], before["status"], before["expires_at"]))

    def test_event_without_reference_or_with_unknown_user_is_skipped(self):
        self.assertEqual(self._post(_event("PAYMENT_CONFIRMED", None, evt_id="e1", payment="p1")).json()["action"], "skipped")
        self.assertEqual(self._post(_event("PAYMENT_CONFIRMED", 9999, evt_id="e2", payment="p2")).json()["action"], "skipped")
        self.assertEqual(self._post(_event("PAYMENT_CONFIRMED", 1, plan="admin", evt_id="e3", payment="p3")).json()["action"], "skipped")

    # ── estado da conta e vínculo com a assinatura (achados da revisão de segurança) ──
    def test_events_never_undo_an_abuse_block(self):
        u = self._user(email="blk@mw.com", plan="pro", status="blocked", sub="sub_1")
        for i, name in enumerate(("PAYMENT_OVERDUE", "PAYMENT_CONFIRMED", "PAYMENT_REFUNDED")):
            r = self._post(_event(name, u["id"], plan="pro", evt_id=f"evt_b{i}", payment=f"pay_b{i}"))
            self.assertEqual(r.json()["action"], "skipped", name)
        self.assertEqual(self.db.get_user_by_id(u["id"])["status"], "blocked")

    def test_payment_does_not_reactivate_an_admin_suspension(self):
        u = self._user(email="adm@mw.com", plan="pro", status="suspended", sub="sub_1")
        r = self._post(_event("PAYMENT_CONFIRMED", u["id"], plan="pro", evt_id="evt_s", payment="pay_s"))
        self.assertEqual(r.json()["action"], "skipped")
        self.assertEqual(self.db.get_user_by_id(u["id"])["status"], "suspended")
        self.assertTrue(any("suspensa pelo admin" in a for a in self.alerts))

    def test_overdue_does_not_grant_grace_to_a_suspended_user(self):
        u = self._user(email="sus@mw.com", plan="pro", status="suspended", sub="sub_1")
        self._post(_event("PAYMENT_OVERDUE", u["id"], plan="pro", evt_id="evt_o", payment="pay_o"))
        self.assertEqual(self.db.get_user_by_id(u["id"])["status"], "suspended")

    def test_after_a_chargeback_a_new_subscription_can_reactivate_the_user(self):
        u = self._user(email="cb@mw.com", plan="pro", status="active", sub="sub_old")
        self._post(_event("PAYMENT_CHARGEBACK_REQUESTED", u["id"], plan="pro", evt_id="evt_c", payment="pay_c", sub="sub_old"))
        self.assertEqual(self.db.get_user_by_id(u["id"])["status"], "suspended")
        # pagamento tardio da mesma assinatura não reativa
        late = self._post(_event("PAYMENT_CONFIRMED", u["id"], plan="pro", evt_id="evt_l", payment="pay_l", sub="sub_old"))
        self.assertEqual(late.json()["action"], "skipped")
        self.assertEqual(self.db.get_user_by_id(u["id"])["status"], "suspended")
        # assinatura nova: reativa
        new = self._post(_event("PAYMENT_CONFIRMED", u["id"], plan="pro", evt_id="evt_n", payment="pay_n", sub="sub_new"))
        self.assertEqual(new.json()["action"], "processed")
        row = self.db.get_user_by_id(u["id"])
        self.assertEqual((row["status"], row["external_sub_id"]), ("active", "sub_new"))

    def test_refund_and_chargeback_cancel_the_subscription_at_asaas(self):
        for i, name in enumerate(("PAYMENT_REFUNDED", "PAYMENT_CHARGEBACK_REQUESTED")):
            u = self._user(email=f"rf{i}@mw.com", plan="pro", sub=f"sub_rf{i}")
            self._post(_event(name, u["id"], plan="pro", evt_id=f"evt_rf{i}", payment=f"pay_rf{i}", sub=f"sub_rf{i}"))
        self.assertEqual(sorted(self.cancelled), ["sub_rf0", "sub_rf1"])

    def test_cancel_failure_at_asaas_alerts_the_admin_and_still_suspends(self):
        self.cancel_status = 500
        u = self._user(email="cf@mw.com", plan="pro", sub="sub_cf")
        r = self._post(_event("PAYMENT_REFUNDED", u["id"], plan="pro", evt_id="evt_cf", payment="pay_cf", sub="sub_cf"))
        self.assertEqual(r.json()["action"], "processed")
        self.assertEqual(self.db.get_user_by_id(u["id"])["status"], "suspended")
        self.assertTrue(any("sub_cf" in a for a in self.alerts))

    def test_overdue_from_another_subscription_does_not_cut_paid_days(self):
        u = self._user(email="two@mw.com", plan="pro", days=25, sub="sub_real")
        before = self.db.get_user_by_id(u["id"])
        r = self._post(_event("PAYMENT_OVERDUE", u["id"], plan="pro", evt_id="evt_x", payment="pay_x", sub="sub_abandoned"))
        self.assertEqual(r.json()["action"], "skipped")
        after = self.db.get_user_by_id(u["id"])
        self.assertEqual((after["status"], after["expires_at"], after["external_sub_id"]), (before["status"], before["expires_at"], "sub_real"))

    def test_overdue_from_the_current_subscription_still_gives_grace(self):
        u = self._user(email="cur@mw.com", plan="pro", days=2, sub="sub_real")
        self._post(_event("PAYMENT_OVERDUE", u["id"], plan="pro", evt_id="evt_g", payment="pay_g", sub="sub_real"))
        self.assertEqual(self.db.get_user_by_id(u["id"])["status"], "past_due")

    def test_upgrade_adopts_the_new_subscription_and_cancels_the_old_one(self):
        u = self._user(email="up@mw.com", plan="core", days=20, sub="sub_core")
        r = self._post(_event("PAYMENT_CONFIRMED", u["id"], plan="pro", evt_id="evt_up", payment="pay_up", sub="sub_pro"))
        self.assertEqual(r.json()["action"], "processed")
        row = self.db.get_user_by_id(u["id"])
        self.assertEqual((row["plan"], row["external_sub_id"]), ("pro", "sub_pro"))
        self.assertEqual(self.cancelled, ["sub_core"])

    def test_late_payment_of_the_old_lower_plan_does_not_downgrade_after_an_upgrade(self):
        u = self._user(email="dg@mw.com", plan="pro", days=20, sub="sub_pro")
        r = self._post(_event("PAYMENT_CONFIRMED", u["id"], plan="core", evt_id="evt_dg", payment="pay_dg", sub="sub_core"))
        self.assertEqual(r.json()["action"], "skipped")
        row = self.db.get_user_by_id(u["id"])
        self.assertEqual((row["plan"], row["external_sub_id"]), ("pro", "sub_pro"))
        self.assertEqual(self.cancelled, [])
        self.assertTrue(any("duplicado" in a for a in self.alerts))

    def test_second_subscription_of_the_same_plan_is_flagged_not_applied(self):
        u = self._user(email="dup@mw.com", plan="pro", days=20, sub="sub_a")
        r = self._post(_event("PAYMENT_CONFIRMED", u["id"], plan="pro", evt_id="evt_dp", payment="pay_dp", sub="sub_b"))
        self.assertEqual(r.json()["action"], "skipped")
        self.assertEqual(self.db.get_user_by_id(u["id"])["external_sub_id"], "sub_a")

    def test_first_payment_adopts_the_subscription(self):
        u = self._user(email="first@mw.com", plan="trial", days=3)
        self._post(_event("PAYMENT_CONFIRMED", u["id"], plan="core", evt_id="evt_f1", payment="pay_f1", sub="sub_first"))
        row = self.db.get_user_by_id(u["id"])
        self.assertEqual((row["plan"], row["status"], row["external_sub_id"], row["gateway"]), ("core", "active", "sub_first", "asaas"))

    # ── falhas de infraestrutura ──
    def test_alert_and_200_when_the_event_cannot_even_be_registered(self):
        with patch.object(self.db, "claim_billing_event", side_effect=RuntimeError("db fora")):
            r = self._post(_event("PAYMENT_CONFIRMED", 1, evt_id="evt_db", payment="pay_db"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["action"], "claim_failed")
        self.assertTrue(any("não pôde ser registrado" in a for a in self.alerts))

    def test_failure_alerts_the_admin_and_stays_200_even_if_marking_it_fails_too(self):
        u = self._user(email="boom@mw.com", plan="trial")
        with patch.object(self.db, "upsert_user", side_effect=RuntimeError("boom")), \
             patch.object(self.db, "finish_billing_event", side_effect=RuntimeError("db fora")):
            r = self._post(_event("PAYMENT_CONFIRMED", u["id"], plan="core", evt_id="evt_bm", payment="pay_bm"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["action"], "failed")
        self.assertTrue(any("Falha ao processar" in a for a in self.alerts))

    def test_trailing_slash_is_served_directly_without_a_redirect(self):
        u = self._user(email="slash@mw.com", plan="trial")
        r = self.client.post("/webhooks/asaas/", json=_event("PAYMENT_CONFIRMED", u["id"], plan="core", evt_id="evt_sl", payment="pay_sl"),
                             headers=self.headers, follow_redirects=False)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.db.get_user_by_id(u["id"])["plan"], "core")
        self.assertEqual(self.client.post("/webhooks/asaas/", json={}, follow_redirects=False).status_code, 401)

    # ── resiliência ──
    def test_invalid_json_after_auth_still_returns_200(self):
        r = self.client.post("/webhooks/asaas", content=b"isso nao e json", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["ok"])

    def test_processing_error_returns_200_and_is_retried_on_redelivery(self):
        u = self._user(plan="trial")
        ev = _event("PAYMENT_CONFIRMED", u["id"], payment="pay_f", evt_id="evt_f")
        with patch.object(self.db, "upsert_user", side_effect=RuntimeError("banco fora")):
            r = self._post(ev)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["action"], "failed")
        self.assertEqual(self._row("paid:pay_f")["status"], "failed")
        self.assertEqual(self.db.get_user_by_id(u["id"])["plan"], "trial")
        again = self._post(ev)  # reenvio: evento que falhou volta a ser processado
        self.assertEqual(again.json()["action"], "processed")
        self.assertEqual(self.db.get_user_by_id(u["id"])["plan"], "core")
        self.assertEqual(self._row("paid:pay_f")["status"], "processed")

    def test_every_event_is_recorded(self):
        u = self._user(plan="core")
        self._post(_event("PAYMENT_CREATED", u["id"], evt_id="evt_created"))
        self.assertEqual(self._row("evt_created")["status"], "skipped")


class SupabaseBillingEventsTests(unittest.TestCase):
    """O PostgREST decide a duplicata pelo índice único; o código só pode pedir `ignore-duplicates`."""

    def _db(self):
        rows: dict[tuple, dict] = {}
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            if request.method == "POST":
                body = json.loads(request.content)
                key = (body["source"], body["event_id"])
                if key in rows:
                    return httpx.Response(200, json=[])  # ignore-duplicates devolve vazio
                rows[key] = dict(body)
                return httpx.Response(201, json=[rows[key]])
            if request.method == "PATCH":
                q = dict(request.url.params)
                key = (q["source"].removeprefix("eq."), q["event_id"].removeprefix("eq."))
                row = rows.get(key)
                want = q.get("status", "").removeprefix("eq.")
                if not row or (want and row["status"] != want):
                    return httpx.Response(200, json=[])
                row.update(json.loads(request.content))
                return httpx.Response(200, json=[row])
            return httpx.Response(405)

        db = SupabaseRestDatabase("https://demo.supabase.co", "srv-key", client=httpx.Client(transport=httpx.MockTransport(handler)))
        return db, rows, calls

    def test_claim_is_true_once_and_asks_postgrest_to_ignore_duplicates(self):
        db, rows, calls = self._db()
        self.assertTrue(db.claim_billing_event("asaas", "paid:pay_1", "PAYMENT_CONFIRMED", {"a": 1}))
        self.assertFalse(db.claim_billing_event("asaas", "paid:pay_1", "PAYMENT_RECEIVED", {"a": 2}))
        post = calls[0]
        self.assertIn("ignore-duplicates", post.headers["Prefer"])
        self.assertEqual(post.url.params["on_conflict"], "source,event_id")
        self.assertEqual(rows[("asaas", "paid:pay_1")]["payload"], {"a": 1})  # a repetição não sobrescreve

    def test_failed_event_can_be_claimed_again_but_processed_cannot(self):
        db, rows, _ = self._db()
        db.claim_billing_event("asaas", "k", "X", {})
        db.finish_billing_event("asaas", "k", "failed", "erro")
        self.assertTrue(db.claim_billing_event("asaas", "k", "X", {}))
        db.finish_billing_event("asaas", "k", "processed")
        self.assertFalse(db.claim_billing_event("asaas", "k", "X", {}))
        self.assertEqual(rows[("asaas", "k")]["status"], "processed")


if __name__ == "__main__":
    unittest.main()
