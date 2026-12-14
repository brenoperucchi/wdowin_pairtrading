# -*- coding: utf-8 -*-
"""POST /api/v1/billing/checkout: início da assinatura pela Asaas (cartão, Pix e boleto).

A Asaas é simulada por httpx.MockTransport. Garantias: preço vem do catálogo; CPF/CNPJ só passa pelo
caminho Pix/boleto e nunca é gravado; quem está com trial vencido consegue assinar; quem já tem o plano não paga duas vezes.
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
from cloud_saas.billing.asaas import AsaasClient
from cloud_saas.database import brt_today_str
from tests.test_cloud_saas import _make_settings

KEY = "$aact_hmlg_000teste"
PLANS = json.dumps({"core": {"name": "CORE", "price_cents": 9700}, "pro": {"name": "PRO", "price_cents": 29700}})
CPF_OK = "111.444.777-35"
PW = "Senha!Forte123"


class FakeAsaas:
    def __init__(self):
        self.requests: list[tuple[str, str, dict]] = []
        self.customers: dict[str, dict] = {}
        self.fail_with: httpx.Response | None = None
        self.sub_count = 0
        self.chk_count = 0
        self.paid_subs: set[str] = set()
        self.no_invoice = False
        self.bad_checkout = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        path = request.url.path.removeprefix("/v3/")
        self.requests.append((request.method, path, body or dict(request.url.params)))
        if self.fail_with is not None:
            return self.fail_with
        if request.method == "GET" and path == "customers":
            ref = request.url.params.get("externalReference", "")
            found = self.customers.get(ref)
            return httpx.Response(200, json={"data": [found] if found else []})
        if request.method == "POST" and path == "customers":
            row = {"id": f"cus_{len(self.customers) + 1}", **body}
            self.customers[body["externalReference"]] = row
            return httpx.Response(200, json=row)
        if request.method == "POST" and path == "checkouts":
            if self.bad_checkout:
                return httpx.Response(200, json={"id": "chk_x"})  # sem link
            self.chk_count += 1
            return httpx.Response(200, json={"id": f"chk_{self.chk_count}", "link": f"https://sandbox.asaas.com/000/checkoutSession/show/chk_{self.chk_count}"})
        if request.method == "POST" and path.startswith("checkouts/") and path.endswith("/cancel"):
            return httpx.Response(200, json={})
        if request.method == "POST" and path == "subscriptions":
            self.sub_count += 1
            return httpx.Response(200, json={"id": f"sub_{self.sub_count}", **body})
        if request.method == "GET" and path.startswith("subscriptions/") and path.endswith("/payments"):
            sid = path.split("/")[1]
            if self.no_invoice:
                return httpx.Response(200, json={"data": []})
            status = "RECEIVED" if sid in self.paid_subs else "PENDING"
            return httpx.Response(200, json={"data": [{"id": "pay_" + sid, "status": status, "invoiceUrl": f"https://sandbox.asaas.com/i/pay_{sid}"}]})
        if request.method == "DELETE" and path.startswith("subscriptions/"):
            return httpx.Response(200, json={"deleted": True, "id": path.split("/")[1]})
        return httpx.Response(404, json={})

    def calls(self, method: str, path: str) -> list[dict]:
        return [b for m, p, b in self.requests if m == method and p == path]


class CheckoutEndpointTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fake = FakeAsaas()
        self.settings = replace(
            _make_settings(os.path.join(self._tmp.name, "t.db")),
            asaas_api_key=KEY, plans_json=PLANS, app_base_url="https://app.test",
        )
        self.app = create_app(self.settings)
        self.app.state.asaas_factory = lambda: AsaasClient(KEY, transport=httpx.MockTransport(self.fake))
        self.client = TestClient(self.app)
        self.db = self.app.state.db
        self._n = 0

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()

    def _login(self, plan="trial", status="active", days=10, email=None, name="Ana Trader", gateway="", sub_id=""):
        self._n += 1
        email = email or f"u{self._n}@mw.com"
        exp = (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0).isoformat()
        user = self.db.upsert_user(
            email=email, password=PW, full_name=name, plan=plan, status=status, expires_at=exp,
            terms_version=self.settings.terms_version, gateway=gateway, external_sub_id=sub_id,
        )
        r = self.client.post("/auth/login", json={"email": email, "password": PW, "device_fp": f"fp-{self._n}"})
        self.assertEqual(r.status_code, 200, r.text)
        return user, {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _post(self, headers, **body):
        return self.client.post("/api/v1/billing/checkout", json=body, headers=headers)

    # ── acesso e validação ──
    def test_requires_login(self):
        self.assertEqual(self.client.post("/api/v1/billing/checkout", json={"plan": "core"}).status_code, 401)

    def test_not_configured_returns_503(self):
        app = create_app(replace(self.settings, asaas_api_key=""))
        try:
            c = TestClient(app)
            app.state.db.upsert_user(email="x@mw.com", password=PW, plan="trial", status="active",
                                     expires_at=(datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
                                     terms_version=self.settings.terms_version)
            tok = c.post("/auth/login", json={"email": "x@mw.com", "password": PW, "device_fp": "f"}).json()["access_token"]
            r = c.post("/api/v1/billing/checkout", json={"plan": "core"}, headers={"Authorization": f"Bearer {tok}"})
            self.assertEqual((r.status_code, r.json()["code"]), (503, "BILLING_NOT_CONFIGURED"))
        finally:
            app.state.db.close()

    def test_plan_without_price_cannot_be_sold(self):
        _, h = self._login()
        r = self._post(h, plan="quant", method="card")  # quant não tem preço no catálogo do teste
        self.assertEqual((r.status_code, r.json()["code"]), (409, "PLAN_NOT_AVAILABLE"))
        self.assertEqual(self.fake.requests, [])

    def test_invalid_plan_and_method(self):
        _, h = self._login()
        self.assertEqual(self._post(h, plan="admin", method="card").json()["code"], "INVALID_PLAN")
        self.assertEqual(self._post(h, plan="core", method="cheque").json()["code"], "INVALID_METHOD")
        self.assertEqual(self.fake.requests, [])

    # ── cartão ──
    def test_card_creates_hosted_checkout_without_asking_for_the_document(self):
        user, h = self._login(name="Ana Trader")
        r = self._post(h, plan="core", method="card")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["url"], "https://sandbox.asaas.com/000/checkoutSession/show/chk_1")
        body = self.fake.calls("POST", "checkouts")[0]
        self.assertEqual(body["billingTypes"], ["CREDIT_CARD"])
        self.assertEqual(body["chargeTypes"], ["RECURRENT"])
        self.assertEqual(body["externalReference"], f"mw:{user['id']}:core")
        self.assertEqual(body["items"][0]["value"], 97.0)
        self.assertEqual(body["subscription"]["cycle"], "MONTHLY")
        self.assertEqual(body["subscription"]["nextDueDate"], f"{brt_today_str()} 23:59:59")
        self.assertEqual(body["callback"]["successUrl"], "https://app.test/subscription/success")
        self.assertEqual(body["callback"]["cancelUrl"], "https://app.test/subscription/cancelled")
        self.assertEqual(body["callback"]["expiredUrl"], "https://app.test/subscription/expired")
        # A Asaas recusa customerData sem CPF/CNPJ (visto no sandbox); a página dela pede os dados do pagador.
        self.assertNotIn("customerData", body)
        self.assertNotIn("customer", body)
        self.assertEqual(self.fake.calls("POST", "customers"), [])

    def test_card_with_document_prefills_the_asaas_page(self):
        user, h = self._login(name="Ana Trader")
        self.assertEqual(self._post(h, plan="core", method="card", cpf_cnpj=CPF_OK).status_code, 200)
        data = self.fake.calls("POST", "checkouts")[0]["customerData"]
        self.assertEqual((data["name"], data["email"], data["cpfCnpj"]), ("Ana Trader", user["email"], "11144477735"))
        self.assertEqual(self.fake.calls("POST", "customers"), [])

    def test_card_with_invalid_document_is_sent_without_prefill(self):
        _, h = self._login()
        self.assertEqual(self._post(h, plan="core", method="card", cpf_cnpj="123").status_code, 200)
        self.assertNotIn("customerData", self.fake.calls("POST", "checkouts")[0])

    # ── Pix e boleto ──
    def test_pix_requires_a_valid_document_before_calling_asaas(self):
        _, h = self._login()
        for bad in ("", "123", "111.444.777-36", "00000000000"):
            r = self._post(h, plan="core", method="pix", cpf_cnpj=bad)
            self.assertEqual((r.status_code, r.json()["code"]), (422, "INVALID_DOCUMENT"), bad)
        self.assertEqual(self.fake.requests, [])

    def test_pix_creates_customer_subscription_and_returns_the_invoice_page(self):
        user, h = self._login()
        r = self._post(h, plan="pro", method="pix", cpf_cnpj=CPF_OK)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["url"], "https://sandbox.asaas.com/i/pay_sub_1")
        cust = self.fake.calls("POST", "customers")[0]
        self.assertEqual(cust["cpfCnpj"], "11144477735")
        self.assertEqual(cust["externalReference"], f"mw:{user['id']}")
        sub = self.fake.calls("POST", "subscriptions")[0]
        self.assertEqual((sub["billingType"], sub["value"], sub["cycle"]), ("PIX", 297.0, "MONTHLY"))
        self.assertEqual(sub["externalReference"], f"mw:{user['id']}:pro")
        self.assertEqual(sub["nextDueDate"], brt_today_str())
        self.assertNotIn("discount", sub)  # desconto tiraria a oferta de Pix Automático

    def test_pix_reuses_the_existing_customer(self):
        _, h = self._login()
        self._post(h, plan="core", method="pix", cpf_cnpj=CPF_OK)
        self._post(h, plan="core", method="pix", cpf_cnpj=CPF_OK)
        self.assertEqual(len(self.fake.calls("POST", "customers")), 1)
        self.assertEqual(len(self.fake.calls("POST", "subscriptions")), 2)

    def test_boleto_is_due_in_three_days(self):
        _, h = self._login()
        self._post(h, plan="core", method="boleto", cpf_cnpj="11.222.333/0001-81")
        sub = self.fake.calls("POST", "subscriptions")[0]
        today = datetime.fromisoformat(brt_today_str()).date()
        self.assertEqual((sub["billingType"], sub["nextDueDate"]), ("BOLETO", (today + timedelta(days=3)).isoformat()))

    def test_document_is_never_stored_by_us(self):
        _, h = self._login()
        self._post(h, plan="core", method="pix", cpf_cnpj=CPF_OK)
        with self.db._lock:
            dump = json.dumps([dict(r) for r in self.db._conn.execute("SELECT * FROM audit_logs").fetchall()], default=str)
            dump += json.dumps([dict(r) for r in self.db._conn.execute("SELECT * FROM profiles").fetchall()], default=str)
        self.assertNotIn("11144477735", dump)
        self.assertNotIn("111.444.777-35", dump)

    # ── quem pode assinar ──
    def test_expired_trial_with_a_live_session_can_still_subscribe(self):
        user, h = self._login(plan="trial", days=10)
        with self.db._lock:
            self.db._conn.execute("UPDATE subscriptions SET expires_at = ? WHERE user_id = ?",
                                  ((datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), user["id"]))
            self.db._conn.commit()
        self.app.state.store.delete(f"user:{user['id']}")
        self.assertEqual(self.client.get("/auth/me", headers=h).json()["code"], "TRIAL_EXPIRED")
        self.assertEqual(self._post(h, plan="core", method="card").status_code, 200)

    def test_already_subscribed_to_same_or_higher_plan_is_refused(self):
        _, h = self._login(plan="pro", days=20)
        self.assertEqual(self._post(h, plan="core", method="card").json()["code"], "ALREADY_SUBSCRIBED")
        self.assertEqual(self._post(h, plan="pro", method="card").json()["code"], "ALREADY_SUBSCRIBED")
        self.assertEqual(self.fake.requests, [])

    def test_upgrade_to_a_higher_plan_is_allowed(self):
        _, h = self._login(plan="core", days=20)
        self.assertEqual(self._post(h, plan="pro", method="card").status_code, 200)

    def test_blocked_account_cannot_subscribe(self):
        user, h = self._login()
        self.db.update_user_status(user["id"], "blocked")
        self.app.state.store.delete(f"user:{user['id']}")
        r = self._post(h, plan="core", method="card")
        self.assertEqual((r.status_code, r.json()["code"]), (403, "ACCOUNT_ABUSE_BLOCKED"))
        self.assertEqual(self.fake.requests, [])

    # ── falhas da Asaas ──
    def test_asaas_rejection_is_a_422_with_the_reason(self):
        _, h = self._login()
        self.fake.fail_with = httpx.Response(400, json={"errors": [{"description": "CPF inválido"}]})
        r = self._post(h, plan="core", method="card")
        self.assertEqual((r.status_code, r.json()["code"]), (422, "PAYMENT_DATA_REJECTED"))
        self.assertIn("CPF inválido", r.json()["detail"])

    def test_asaas_outage_is_a_502_without_leaking_details(self):
        _, h = self._login()
        self.fake.fail_with = httpx.Response(500, json={"secret": "detalhe interno"})
        r = self._post(h, plan="core", method="card")
        self.assertEqual((r.status_code, r.json()["code"]), (502, "BILLING_PROVIDER_ERROR"))
        self.assertNotIn("detalhe interno", r.text)

    def test_wrong_key_is_a_502_and_does_not_reveal_it(self):
        _, h = self._login()
        self.fake.fail_with = httpx.Response(401, json={})
        r = self._post(h, plan="core", method="card")
        self.assertEqual(r.status_code, 502)
        self.assertNotIn(KEY, r.text)

    def test_start_is_audited(self):
        user, h = self._login()
        self._post(h, plan="core", method="card")
        with self.db._lock:
            rows = [dict(r) for r in self.db._conn.execute(
                "SELECT event_type, details FROM audit_logs WHERE event_type = 'BILLING_CHECKOUT_STARTED'").fetchall()]
        self.assertEqual(len(rows), 1)
        self.assertIn('"plan": "core"', rows[0]["details"].replace('":"', '": "'))

    # ── sessão restrita (trial vencido / plano suspenso): allowlist fechada ──
    BILLING_ALLOWLIST = {
        ("GET", "/api/v1/billing/plans"),
        ("GET", "/api/v1/billing/status"),
        ("GET", "/api/v1/billing/subscription"),
        ("POST", "/api/v1/billing/checkout"),
        ("POST", "/api/v1/billing/cancel"),
    }

    # Rotas só de sessão (sem checar assinatura): precisam funcionar para quem está restrito e não expõem dado pago.
    SESSION_ROUTES = {("POST", "/auth/accept-terms"), ("POST", "/auth/logout")}

    def _protected_routes(self):
        """Rotas montadas por _make_auth_dep (exigem login de assinante), achadas pela árvore de dependências."""
        from fastapi.routing import APIRoute

        def uses_auth(dep) -> bool:
            if "_make_auth_dep" in getattr(dep.call, "__qualname__", ""):
                return True
            return any(uses_auth(d) for d in dep.dependencies)

        found = []
        for r in self.app.routes:
            if isinstance(r, APIRoute) and uses_auth(r.dependant):
                for m in r.methods & {"GET", "POST"}:
                    found.append((m, r.path))
        return found

    def _call(self, method, path, headers):
        path = path.replace("{user_id}", "1").replace("{date}", "2026-11-26")
        return self.client.request(method, path, headers=headers, json={} if method == "POST" else None)

    def test_restricted_token_only_reaches_the_billing_allowlist(self):
        cases = {
            "trial vencido": self._login(plan="trial", days=-1),
            "plano suspenso": self._login(plan="pro", status="suspended", days=20),
            "assinatura vencida": self._login(plan="core", days=-2),
        }
        routes = self._protected_routes()
        non_billing = [rt for rt in routes if rt not in self.BILLING_ALLOWLIST and not rt[1].startswith("/api/v1/billing/")]
        self.assertGreaterEqual(len(non_billing), 6, f"a descoberta de rotas ficou vazia: {routes}")
        for label, (_user, h) in cases.items():
            for method, path in routes:
                if (method, path) in self.SESSION_ROUTES:
                    continue  # logout encerra a sessão: tem teste próprio abaixo
                r = self._call(method, path, h)
                if (method, path) in self.BILLING_ALLOWLIST:
                    self.assertNotIn(r.status_code, (401, 403), f"{label}: {method} {path} deveria alcançar a rota ({r.text[:120]})")
                else:
                    self.assertEqual(r.status_code, 403, f"{label}: {method} {path} vazou ({r.status_code})")
                    self.assertIn(r.json()["code"], ("TRIAL_EXPIRED", "SUBSCRIPTION_INACTIVE"), f"{label}: {method} {path}")

    def test_restricted_user_can_accept_new_terms_and_log_out(self):
        user, h = self._login(plan="trial", days=-1, email="terms@mw.com")
        with self.db._lock:
            self.db._conn.execute("DELETE FROM terms_acceptance WHERE user_id = ?", (user["id"],))
            self.db._conn.commit()
        self.app.state.store.delete(f"user:{user['id']}")
        # termos desatualizados travam as rotas de cobrança até aceitar
        self.assertEqual(self.client.get("/api/v1/billing/plans", headers=h).json()["code"], "TERMS_NOT_ACCEPTED")
        r = self.client.post("/auth/accept-terms", json={"terms_version": self.settings.terms_version}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.get("/api/v1/billing/plans", headers=h).status_code, 200)
        self.assertEqual(self.client.post("/auth/logout", headers=h).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/billing/plans", headers=h).status_code, 401)

    def test_blocked_account_cannot_accept_terms_or_logout_routes(self):
        user, h = self._login(email="blk2@mw.com")
        self.db.update_user_status(user["id"], "blocked")
        self.app.state.store.delete(f"user:{user['id']}")
        self.assertEqual(self.client.post("/auth/accept-terms", json={}, headers=h).status_code, 403)

    def test_restricted_logins_never_count_towards_the_abuse_block(self):
        self._n += 1
        email = f"many{self._n}@mw.com"
        exp = (datetime.now(timezone.utc) - timedelta(days=1)).replace(microsecond=0).isoformat()
        self.db.upsert_user(email=email, password=PW, plan="trial", status="active", expires_at=exp, terms_version=self.settings.terms_version)
        for i in range(self.settings.max_device_switches_per_day + 4):
            r = self.client.post("/auth/login", json={"email": email, "password": PW, "device_fp": f"dev-{i}"})
            self.assertEqual(r.status_code, 200, f"login {i}: {r.text}")
        self.assertEqual(self.db.get_user_by_email(email)["status"], "active")

    def test_billing_routes_are_the_only_ones_using_the_relaxed_dependency(self):
        relaxed = {(m, p) for m, p in self._protected_routes() if p.startswith("/api/v1/billing/")}
        self.assertEqual(relaxed, self.BILLING_ALLOWLIST)
        session_only = {(m, p) for m, p in self._protected_routes() if p.startswith("/auth/")} & self.SESSION_ROUTES
        self.assertEqual(session_only, self.SESSION_ROUTES)

    def test_restricted_login_flags_the_reason_and_normal_login_does_not(self):
        self._n += 1
        email = f"flag{self._n}@mw.com"
        exp = (datetime.now(timezone.utc) - timedelta(days=1)).replace(microsecond=0).isoformat()
        self.db.upsert_user(email=email, password=PW, plan="trial", status="active", expires_at=exp, terms_version=self.settings.terms_version)
        r = self.client.post("/auth/login", json={"email": email, "password": PW, "device_fp": "f1"})
        self.assertEqual((r.status_code, r.json()["restricted"]), (200, "TRIAL_EXPIRED"))
        self._login(plan="pro", days=20, email="ok@mw.com")
        r = self.client.post("/auth/login", json={"email": "ok@mw.com", "password": PW, "device_fp": "f2"})
        self.assertEqual(r.json()["restricted"], "")

    def test_blocked_account_still_cannot_login(self):
        user, _ = self._login(email="blk@mw.com")
        self.db.update_user_status(user["id"], "blocked")
        r = self.client.post("/auth/login", json={"email": "blk@mw.com", "password": PW, "device_fp": "fp-blk"})
        self.assertEqual((r.status_code, r.json()["code"]), (403, "ACCOUNT_ABUSE_BLOCKED"))

    def test_wrong_password_still_fails_for_expired_user(self):
        user, _ = self._login(plan="trial", days=-1, email="pw@mw.com")
        r = self.client.post("/auth/login", json={"email": "pw@mw.com", "password": "errada", "device_fp": "x"})
        self.assertEqual((r.status_code, r.json()["code"]), (401, "INVALID_CREDENTIALS"))

    # ── status, assinatura e cancelamento ──
    def test_plans_lists_the_catalog_and_marks_unpriced_as_unavailable(self):
        _, h = self._login()
        body = self.client.get("/api/v1/billing/plans", headers=h).json()
        by = {p["key"]: p for p in body["plans"]}
        self.assertTrue(by["core"]["available"])
        self.assertEqual(by["core"]["price_cents"], 9700)
        self.assertFalse(by["quant"]["available"])
        self.assertEqual(body["methods"], ["card", "pix", "boleto"])

    def test_status_reports_restriction(self):
        _, h = self._login(plan="trial", days=-1)
        st = self.client.get("/api/v1/billing/status", headers=h).json()
        self.assertEqual((st["active"], st["restricted_reason"]), (False, "TRIAL_EXPIRED"))
        _, h2 = self._login(plan="pro", days=20)
        st2 = self.client.get("/api/v1/billing/status", headers=h2).json()
        self.assertEqual((st2["active"], st2["restricted_reason"], st2["plan"]), (True, "", "pro"))

    def _paid_user(self, sub_id="sub_9", plan="pro"):
        return self._login(plan=plan, days=20, gateway="asaas", sub_id=sub_id)

    def test_cancel_cancels_at_asaas_and_keeps_access_until_the_end(self):
        user, h = self._paid_user()
        sub = self.client.get("/api/v1/billing/subscription", headers=h).json()["subscription"]
        self.assertTrue(sub["cancelable"])
        r = self.client.post("/api/v1/billing/cancel", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.fake.calls("DELETE", "subscriptions/sub_9"), [{}])
        self.assertEqual(r.json()["already"], False)
        sub2 = self.client.get("/api/v1/billing/subscription", headers=h).json()["subscription"]
        self.assertFalse(sub2["cancelable"])
        self.assertIsNotNone(sub2["cancel_requested_at"])
        self.assertTrue(sub2["active"])  # o acesso pago continua
        self.assertEqual(self.client.get("/auth/me", headers=h).status_code, 200)

    def test_cancel_twice_does_not_call_asaas_again(self):
        _, h = self._paid_user()
        self.client.post("/api/v1/billing/cancel", headers=h)
        r = self.client.post("/api/v1/billing/cancel", headers=h)
        self.assertEqual((r.status_code, r.json()["already"]), (200, True))
        self.assertEqual(len(self.fake.calls("DELETE", "subscriptions/sub_9")), 1)

    def test_cancel_without_a_paid_asaas_subscription_is_refused(self):
        _, h = self._login(plan="trial", days=10)
        r = self.client.post("/api/v1/billing/cancel", headers=h)
        self.assertEqual((r.status_code, r.json()["code"]), (409, "NO_ACTIVE_SUBSCRIPTION"))
        self.assertEqual(self.fake.requests, [])

    def test_cancel_is_never_triggered_by_another_users_subscription(self):
        a, ha = self._paid_user(sub_id="sub_A")
        b, hb = self._paid_user(sub_id="sub_B")
        self.client.post("/api/v1/billing/cancel", headers=ha)
        self.assertEqual(len(self.fake.calls("DELETE", "subscriptions/sub_A")), 1)
        self.assertEqual(self.fake.calls("DELETE", "subscriptions/sub_B"), [])

    def test_cancel_asaas_failure_is_a_502_and_does_not_mark_cancelled(self):
        _, h = self._paid_user()
        self.fake.fail_with = httpx.Response(500, json={})
        r = self.client.post("/api/v1/billing/cancel", headers=h)
        self.assertEqual((r.status_code, r.json()["code"]), (502, "BILLING_PROVIDER_ERROR"))
        self.fake.fail_with = None
        self.assertTrue(self.client.get("/api/v1/billing/subscription", headers=h).json()["subscription"]["cancelable"])

    # ── tentativas abandonadas, limite por usuário e respostas estranhas (revisão de segurança) ──
    def test_a_new_attempt_cancels_the_previous_unpaid_pix_subscription(self):
        _, h = self._login()
        self._post(h, plan="core", method="pix", cpf_cnpj=CPF_OK)
        self._post(h, plan="core", method="pix", cpf_cnpj=CPF_OK)
        self.assertEqual(len(self.fake.calls("DELETE", "subscriptions/sub_1")), 1)
        self.assertEqual(self.fake.calls("DELETE", "subscriptions/sub_2"), [])

    def test_a_previous_attempt_that_was_already_paid_is_never_cancelled(self):
        _, h = self._login()
        self._post(h, plan="core", method="pix", cpf_cnpj=CPF_OK)
        self.fake.paid_subs.add("sub_1")  # pagou, o webhook ainda não chegou
        self._post(h, plan="core", method="pix", cpf_cnpj=CPF_OK)
        self.assertEqual(self.fake.calls("DELETE", "subscriptions/sub_1"), [])

    def test_a_new_card_attempt_cancels_the_previous_checkout_session(self):
        _, h = self._login()
        self._post(h, plan="core", method="card")
        self._post(h, plan="core", method="card")
        self.assertEqual(len(self.fake.calls("POST", "checkouts/chk_1/cancel")), 1)
        self.assertEqual(self.fake.calls("POST", "checkouts/chk_2/cancel"), [])

    def test_failing_to_cancel_the_previous_attempt_does_not_fail_the_new_one(self):
        _, h = self._login()
        self._post(h, plan="core", method="pix", cpf_cnpj=CPF_OK)
        orig = self.fake.__call__
        def flaky(request):
            if request.method == "DELETE":
                return httpx.Response(500, json={})
            return orig(request)
        self.app.state.asaas_factory = lambda: AsaasClient(KEY, transport=httpx.MockTransport(flaky))
        r = self._post(h, plan="core", method="pix", cpf_cnpj=CPF_OK)
        self.assertEqual(r.status_code, 200, r.text)

    def test_the_current_subscription_is_never_cancelled_as_a_pending_attempt(self):
        user, h = self._login(plan="core", days=20, gateway="asaas", sub_id="sub_live")
        self.db.log_audit(user_id=user["id"], event_type="BILLING_CHECKOUT_STARTED",
                          details={"plan": "core", "method": "pix", "provider_id": "sub_live"})
        self._post(h, plan="pro", method="pix", cpf_cnpj=CPF_OK)
        self.assertEqual(self.fake.calls("DELETE", "subscriptions/sub_live"), [])

    def test_per_user_rate_limit(self):
        _, h = self._login()
        codes = [self._post(h, plan="core", method="card").status_code for _ in range(12)]
        self.assertEqual(codes[:10], [200] * 10)
        self.assertEqual(codes[10:], [429, 429])

    def test_pix_without_an_invoice_link_does_not_leave_an_orphan_subscription(self):
        _, h = self._login()
        self.fake.no_invoice = True
        r = self._post(h, plan="core", method="pix", cpf_cnpj=CPF_OK)
        self.assertEqual((r.status_code, r.json()["code"]), (502, "BILLING_PROVIDER_ERROR"))
        self.assertEqual(len(self.fake.calls("DELETE", "subscriptions/sub_1")), 1)

    def test_unexpected_provider_response_is_a_502_not_a_500(self):
        _, h = self._login()
        self.fake.bad_checkout = True
        r = self._post(h, plan="core", method="card")
        self.assertEqual((r.status_code, r.json()["code"]), (502, "BILLING_PROVIDER_ERROR"))


if __name__ == "__main__":
    unittest.main()
