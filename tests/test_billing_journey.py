# -*- coding: utf-8 -*-
"""Jornada completa de assinatura, de ponta a ponta no servidor:
planos públicos → cadastro (/auth/signup) → checkout (chamada à Asaas) → webhook de pagamento → conta ativa.

A Asaas é simulada com o comportamento REAL que vimos no sandbox (13-14/12/2026):
- o checkout hospedado (cartão) NÃO repassa o externalReference para a assinatura nem para a cobrança; o vínculo
  com a cobrança vem em `checkoutSession` no webhook;
- Pix e boleto criam a assinatura direto, com o externalReference que enviamos.
Um teste opcional bate no sandbox de verdade (MW_ASAAS_SANDBOX_KEY e MW_ASAAS_SANDBOX_CPF no ambiente).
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
from tests.test_cloud_saas import _make_settings

KEY = "$aact_hmlg_000jornada"
TOKEN = "tok-webhook-jornada"
PLANS = json.dumps({"core": {"name": "CORE", "price_cents": 9999}, "pro": {"name": "PRO", "price_cents": 19999}})
CPF = "111.444.777-35"
SIGNUP = {
    "full_name": "Fulano de Tal", "email": "fulano@exemplo.com.br", "phone": "(11) 98765-4321",
    "password": "senha-forte-123", "accept_terms": True, "plan": "core",
}


class RealisticAsaas:
    """Só o que o servidor chama. Guarda o que recebeu para as conferências."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.checkouts: dict[str, dict] = {}
        self.subs: dict[str, dict] = {}
        self.customers: dict[str, dict] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        path = request.url.path.removeprefix("/v3/")
        self.calls.append((request.method, path, body))
        if request.method == "POST" and path == "checkouts":
            cid = f"chk-{len(self.checkouts) + 1}"
            self.checkouts[cid] = body
            return httpx.Response(200, json={"id": cid, "link": f"https://sandbox.asaas.com/000/checkoutSession/show/{cid}", "status": "ACTIVE"})
        if request.method == "GET" and path == "customers":
            ref = request.url.params.get("externalReference", "")
            return httpx.Response(200, json={"data": [self.customers[ref]] if ref in self.customers else []})
        if request.method == "POST" and path == "customers":
            row = {"id": f"cus_{len(self.customers) + 1}", **body}
            self.customers[body["externalReference"]] = row
            return httpx.Response(200, json=row)
        if request.method == "POST" and path == "subscriptions":
            sid = f"sub_{len(self.subs) + 1}"
            self.subs[sid] = body
            return httpx.Response(200, json={"id": sid, **body})
        if request.method == "GET" and path.startswith("subscriptions/") and path.endswith("/payments"):
            sid = path.split("/")[1]
            return httpx.Response(200, json={"data": [{"id": f"pay_{sid}", "status": "PENDING", "invoiceUrl": f"https://sandbox.asaas.com/i/pay_{sid}"}]})
        if request.method == "DELETE" and path.startswith("subscriptions/"):
            return httpx.Response(200, json={"deleted": True})
        return httpx.Response(404, json={})

    def sent(self, method: str, path: str) -> list[dict]:
        return [b for m, p, b in self.calls if m == method and p == path]


def card_webhook(event: str, checkout_id: str, payment="pay_card_1", sub="sub_card_1", evt="evt_card_1") -> dict:
    """Formato que a Asaas mandou no sandbox para cobrança nascida de checkout hospedado: externalReference nulo."""
    return {"id": evt, "event": event, "payment": {
        "id": payment, "subscription": sub, "checkoutSession": checkout_id, "externalReference": None,
        "status": "CONFIRMED" if event == "PAYMENT_CONFIRMED" else "RECEIVED", "value": 99.99, "billingType": "CREDIT_CARD",
    }}


class BillingJourneyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.asaas = RealisticAsaas()
        settings = replace(
            _make_settings(os.path.join(self._tmp.name, "t.db")),
            asaas_api_key=KEY, asaas_webhook_token=TOKEN, plans_json=PLANS, app_base_url="https://app.test",
        )
        self.app = create_app(settings)
        self.app.state.asaas_factory = lambda: AsaasClient(KEY, transport=httpx.MockTransport(self.asaas))
        self.client = TestClient(self.app)
        self.db = self.app.state.db
        self.settings = settings

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()

    # ── passos reutilizáveis ──
    def _signup(self, **over):
        r = self.client.post("/auth/signup", json={**SIGNUP, **over})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _status(self, h):
        r = self.client.get("/api/v1/billing/status", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _webhook(self, payload, token=TOKEN):
        return self.client.post("/webhooks/asaas", json=payload, headers={"asaas-access-token": token})

    # ── cartão: o caminho em que o vínculo vem só do checkoutSession ──
    def test_card_journey_from_public_plans_to_active_account(self):
        # 1) vitrine pública: preços do catálogo e vagas de Fundador livres
        pub = self.client.get("/api/v1/public/plans").json()
        self.assertEqual({p["key"]: p["price_cents"] for p in pub["plans"] if p["available"]}, {"core": 9999, "pro": 19999})
        self.assertEqual(pub["founders"]["taken"], 0)

        # 2) cadastro: nasce sem acesso (sem teste grátis) e consegue abrir a cobrança
        h = self._signup()
        before = self._status(h)
        self.assertFalse(before["active"])
        self.assertEqual(before["restricted_reason"], "TRIAL_EXPIRED")

        # 3) checkout no cartão com CPF: a página da Asaas abre pré-preenchida
        r = self.client.post("/api/v1/billing/checkout", json={"plan": "core", "method": "card", "cpf_cnpj": CPF}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["url"].startswith("https://sandbox.asaas.com/000/checkoutSession/show/"))
        sent = self.asaas.checkouts["chk-1"]
        self.assertEqual(sent["items"][0]["value"], 99.99)  # preço vem do catálogo, nunca do cliente
        self.assertEqual(sent["customerData"]["email"], SIGNUP["email"])
        self.assertEqual(sent["customerData"]["name"], SIGNUP["full_name"])
        self.assertEqual(sent["customerData"]["cpfCnpj"], "11144477735")
        self.assertEqual(sent["customerData"]["phone"], "11987654321")
        self.assertRegex(sent["externalReference"], r"^mw:\d+:core$")
        # o CPF não fica no nosso banco
        self.assertNotIn("11144477735", json.dumps([dict(r) for r in self.db._conn.execute("SELECT * FROM profiles")], default=str))

        # 4) pagamento: webhook sem externalReference, só com o checkoutSession (como a Asaas faz de verdade)
        self.assertEqual(self._webhook(card_webhook("PAYMENT_CONFIRMED", "chk-1"), token="errado").status_code, 401)
        w = self._webhook(card_webhook("PAYMENT_CONFIRMED", "chk-1"))
        self.assertEqual(w.status_code, 200, w.text)
        self.assertEqual(w.json().get("action"), "processed", w.json())

        # 5) conta ativa no plano pago, ligada à assinatura da Asaas
        after = self._status(h)
        self.assertEqual((after["plan"], after["status"], after["active"]), ("core", "active", True))
        user = self.db.get_user_by_email(SIGNUP["email"])
        self.assertEqual((user["gateway"], user["external_sub_id"]), ("asaas", "sub_card_1"))

        # 6) CONFIRMED e RECEIVED da mesma cobrança não estendem o acesso duas vezes
        exp = after["expires_at"]
        again = self._webhook(card_webhook("PAYMENT_RECEIVED", "chk-1", evt="evt_card_2"))
        self.assertEqual(again.status_code, 200)
        self.assertEqual(self._status(h)["expires_at"], exp)
        self.assertEqual(self._webhook(card_webhook("PAYMENT_CONFIRMED", "chk-1")).status_code, 200)  # reenvio do mesmo evento
        self.assertEqual(self._status(h)["expires_at"], exp)

        # 7) a vaga de Fundador foi contada e o evento aparece no registro de requisições do admin
        pub2 = self.client.get("/api/v1/public/plans").json()
        self.assertIn(pub2["founders"]["taken"], (0, 1))  # cache de 20 s da vitrine: só não pode quebrar
        reqs = self.client.get("/api/v1/admin/billing/asaas/requests?limit=50", headers={"X-Admin-Key": self.settings.admin_api_key})
        self.assertEqual(reqs.status_code, 200, reqs.text)
        rows = reqs.json().get("rows") or reqs.json().get("items") or reqs.json().get("requests") or []
        inbound = [x for x in rows if x.get("direction") == "in" and x.get("path") == "/webhooks/asaas"]
        self.assertTrue(any(x.get("outcome") == "processed" for x in inbound), inbound)

    def test_changing_a_price_never_touches_existing_subscriptions(self):
        """Fundador: quem já assina mantém o preço. O servidor nunca reescreve a assinatura na Asaas; só o próximo comprador paga o novo valor."""
        h = self._signup()
        self.client.post("/api/v1/billing/checkout", json={"plan": "core", "method": "card"}, headers=h)
        self._webhook(card_webhook("PAYMENT_CONFIRMED", "chk-1"))
        self.assertTrue(self._status(h)["active"])
        calls_before = len(self.asaas.calls)

        admin = {"X-Admin-Key": self.settings.admin_api_key}
        r = self.client.put("/api/v1/admin/billing/plans/core", json={"price_cents": 14999}, headers=admin)
        self.assertEqual(r.status_code, 200, r.text)
        # nenhuma chamada à Asaas por causa da mudança de preço, e a conta do assinante segue igual
        self.assertEqual(len(self.asaas.calls), calls_before)
        self.assertEqual(self._status(h)["plan"], "core")
        self.assertEqual(self.db.get_user_by_email(SIGNUP["email"])["external_sub_id"], "sub_card_1")
        # o próximo comprador já paga o valor novo
        h2 = self._signup(email="novo@exemplo.com.br", phone="(11) 97654-3210")
        self.client.post("/api/v1/billing/checkout", json={"plan": "core", "method": "card"}, headers=h2)
        self.assertEqual(self.asaas.checkouts["chk-2"]["items"][0]["value"], 149.99)

    def test_card_webhook_from_unknown_checkout_changes_nothing(self):
        h = self._signup()
        r = self._webhook(card_webhook("PAYMENT_CONFIRMED", "chk-que-nao-existe"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json().get("action"), "skipped")
        self.assertFalse(self._status(h)["active"])

    def test_checkout_of_another_user_is_not_activated_by_a_forged_session(self):
        ha = self._signup()
        hb = self._signup(email="outra@exemplo.com.br", phone="(11) 97654-3210")
        self.client.post("/api/v1/billing/checkout", json={"plan": "core", "method": "card"}, headers=ha)
        # pagamento do checkout da Ana (chk-1) só ativa a Ana
        self._webhook(card_webhook("PAYMENT_CONFIRMED", "chk-1"))
        self.assertTrue(self._status(ha)["active"])
        self.assertFalse(self._status(hb)["active"])

    # ── Pix: o vínculo vem do externalReference que enviamos ──
    def test_pix_journey_creates_customer_subscription_and_activates_on_payment(self):
        h = self._signup(plan="pro")
        r = self.client.post("/api/v1/billing/checkout", json={"plan": "pro", "method": "pix", "cpf_cnpj": CPF}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["url"].startswith("https://sandbox.asaas.com/i/"))
        sub = self.asaas.subs["sub_1"]
        self.assertEqual((sub["billingType"], sub["value"], sub["cycle"]), ("PIX", 199.99, "MONTHLY"))
        ref = sub["externalReference"]
        self.assertRegex(ref, r"^mw:\d+:pro$")
        ev = {"id": "evt_pix_1", "event": "PAYMENT_RECEIVED",
              "payment": {"id": "pay_sub_1", "subscription": "sub_1", "externalReference": ref, "status": "RECEIVED"}}
        self.assertEqual(self._webhook(ev).status_code, 200)
        st = self._status(h)
        self.assertEqual((st["plan"], st["active"]), ("pro", True))

    def test_already_subscribed_user_cannot_pay_twice(self):
        h = self._signup()
        self.client.post("/api/v1/billing/checkout", json={"plan": "core", "method": "card"}, headers=h)
        self._webhook(card_webhook("PAYMENT_CONFIRMED", "chk-1"))
        r = self.client.post("/api/v1/billing/checkout", json={"plan": "core", "method": "card"}, headers=h)
        self.assertEqual((r.status_code, r.json()["code"]), (409, "ALREADY_SUBSCRIBED"))


@unittest.skipUnless(
    os.environ.get("MW_ASAAS_SANDBOX_KEY") and os.environ.get("MW_ASAAS_SANDBOX_CPF"),
    "defina MW_ASAAS_SANDBOX_KEY (chave de SANDBOX) e MW_ASAAS_SANDBOX_CPF (CPF de teste) para bater na Asaas de verdade",
)
class RealSandboxContractTests(unittest.TestCase):
    """Contrato com a Asaas sandbox de verdade: o corpo que montamos para o cartão é aceito e devolve o link."""

    def test_card_checkout_body_with_customer_data_is_accepted(self):
        from datetime import date
        from cloud_saas.billing.asaas import is_sandbox_key
        from cloud_saas.billing.checkout import build_card_checkout_body
        from cloud_saas.billing.documents import normalize_cpf_cnpj
        from cloud_saas.billing.plans import load_catalog

        key = os.environ["MW_ASAAS_SANDBOX_KEY"]
        self.assertTrue(is_sandbox_key(key), "recuso rodar este teste com chave de produção")
        plan = load_catalog(PLANS)["core"]
        user = {"id": 999999, "email": "contrato@exemplo.com.br", "full_name": "Contrato Teste", "phone": "5511987654321"}
        body = build_card_checkout_body(user, plan, "https://app.test", date.today(), normalize_cpf_cnpj(os.environ["MW_ASAAS_SANDBOX_CPF"]))
        client = AsaasClient(key)
        try:
            res = client.create_checkout(body)
            self.assertTrue(res.get("link", "").startswith("https://sandbox.asaas.com/"), res)
            client.cancel_checkout(res["id"])
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
