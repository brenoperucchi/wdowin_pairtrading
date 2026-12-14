# -*- coding: utf-8 -*-
"""Início da assinatura: cria na Asaas o Checkout (cartão) ou a assinatura (Pix e boleto).

Caminhos, por limitação da própria Asaas (confirmada no sandbox):
- Cartão: Checkout hospedado com `RECURRENT`. A página da Asaas pede e-mail, nome, CPF/CNPJ, celular, endereço e cartão.
  O Checkout recorrente só aceita cartão.
- Pix e boleto: assinatura pela API. O cliente precisa existir com CPF/CNPJ, que recebemos no formulário e só
  repassamos. A resposta traz a página de pagamento da primeira cobrança (`invoiceUrl`).
Em ambos o vínculo com o usuário é o `externalReference` (`mw:<usuario>:<plano>`), que volta nos webhooks.
"""

from __future__ import annotations

from datetime import date, timedelta
import re
from typing import Any

from cloud_saas.billing.asaas import (
    AsaasClient,
    AsaasError,
    AsaasNotFoundError,
    AsaasValidationError,
    make_external_reference,
)
from cloud_saas.billing.documents import normalize_cpf_cnpj
from cloud_saas.billing.plans import Plan

METHODS = ("card", "pix", "boleto")
BOLETO_DUE_DAYS = 3
CARD_CHECKOUT_MINUTES = 60


class CheckoutError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        self.status, self.code, self.detail = status, code, detail
        super().__init__(detail)


def _phone_digits(raw: str) -> str:
    d = re.sub(r"\D", "", raw or "")
    return d[2:] if d.startswith("55") and len(d) > 11 else d


def build_card_checkout_body(
    user: dict[str, Any], plan: Plan, app_base_url: str, today: date, document: str = ""
) -> dict[str, Any]:
    base = app_base_url.rstrip("/")
    # `customerData` só vai completo: no sandbox a Asaas recusa o pré-preenchimento parcial ("cpfCnpj deve ser
    # informado"). Sem CPF/CNPJ informado, a página dela pede nome, e-mail, CPF/CNPJ e celular.
    body = {
        "billingTypes": ["CREDIT_CARD"],
        "chargeTypes": ["RECURRENT"],
        "minutesToExpire": CARD_CHECKOUT_MINUTES,
        "externalReference": make_external_reference(user["id"], plan.key),
        "callback": {
            "successUrl": f"{base}/subscription/success",
            "cancelUrl": f"{base}/subscription/cancelled",
            "expiredUrl": f"{base}/subscription/expired",
        },
        "items": [{"name": f"Magic Walls {plan.name}"[:30], "description": "Assinatura", "quantity": 1, "value": plan.value}],
        "subscription": {"cycle": plan.cycle, "nextDueDate": f"{today.isoformat()} 23:59:59"},
    }
    if document:
        data = {"name": user.get("full_name") or user["email"], "email": user["email"], "cpfCnpj": document}
        phone = _phone_digits(user.get("phone") or "")
        if phone:
            data["phone"] = phone
        body["customerData"] = data
    return body


def start_checkout(
    client: AsaasClient,
    user: dict[str, Any],
    plan: Plan,
    method: str,
    cpf_cnpj: str,
    app_base_url: str,
    today: date,
) -> dict[str, Any]:
    if method not in METHODS:
        raise CheckoutError(422, "INVALID_METHOD", "Meio de pagamento inválido.")
    if not plan.sellable:
        raise CheckoutError(409, "PLAN_NOT_AVAILABLE", "Este plano ainda não está disponível para assinatura.")
    reference = make_external_reference(user["id"], plan.key)
    try:
        if method == "card":
            document = normalize_cpf_cnpj(cpf_cnpj)  # opcional no cartão: só serve para pré-preencher a página da Asaas
            try:
                checkout = client.create_checkout(build_card_checkout_body(user, plan, app_base_url, today, document))
            except AsaasValidationError:
                if not document:
                    raise
                # A Asaas recusou o pré-preenchimento: segue sem ele, a página dela pede os dados.
                checkout = client.create_checkout(build_card_checkout_body(user, plan, app_base_url, today))
            link = checkout.get("link") if isinstance(checkout, dict) else None
            if not link:
                raise CheckoutError(502, "BILLING_PROVIDER_ERROR", "Resposta inesperada do provedor de pagamento. Tente de novo.")
            return {"url": link, "method": method, "expires_in_min": CARD_CHECKOUT_MINUTES, "provider_id": checkout.get("id", "")}

        document = normalize_cpf_cnpj(cpf_cnpj)
        if not document:
            raise CheckoutError(422, "INVALID_DOCUMENT", "Informe um CPF ou CNPJ válido para pagar com Pix ou boleto.")
        customer = client.find_customer_by_external_reference(f"mw:{user['id']}")
        if not customer:
            customer = client.create_customer(
                user.get("full_name") or user["email"], user["email"], document,
                phone=_phone_digits(user.get("phone") or ""), external_reference=f"mw:{user['id']}",
            )
        if not isinstance(customer, dict) or not customer.get("id"):
            raise CheckoutError(502, "BILLING_PROVIDER_ERROR", "Resposta inesperada do provedor de pagamento. Tente de novo.")
        due = today + timedelta(days=BOLETO_DUE_DAYS if method == "boleto" else 0)
        sub = client.create_subscription(
            customer["id"], "PIX" if method == "pix" else "BOLETO", plan.value, due.isoformat(),
            plan.cycle, f"Magic Walls {plan.name}", reference,
        )
        if not isinstance(sub, dict) or not sub.get("id"):
            raise CheckoutError(502, "BILLING_PROVIDER_ERROR", "Resposta inesperada do provedor de pagamento. Tente de novo.")
        url = ""
        try:
            payments = client.list_subscription_payments(sub["id"])
            url = (payments[0].get("invoiceUrl") if payments else "") or ""
        finally:
            if not url:
                # Sem link não há o que pagar: não deixa a assinatura órfã cobrando na Asaas.
                try:
                    client.cancel_subscription(sub["id"])
                except AsaasError:
                    pass
        if not url:
            raise CheckoutError(502, "BILLING_PROVIDER_ERROR", "A cobrança foi criada mas o link de pagamento ainda não está disponível. Tente de novo.")
        return {"url": url, "method": method, "provider_id": sub["id"]}
    except CheckoutError:
        raise
    except AsaasValidationError as exc:
        raise CheckoutError(422, "PAYMENT_DATA_REJECTED", f"Dados recusados pelo provedor de pagamento: {exc}") from exc
    except AsaasError as exc:
        raise CheckoutError(502, "BILLING_PROVIDER_ERROR", "Não foi possível falar com o provedor de pagamento agora.") from exc


def cancel_pending_attempt(client: AsaasClient, method: str, provider_id: str) -> str:
    """Cancela uma tentativa de assinatura anterior que não virou pagamento (melhor esforço; nunca levanta).

    Devolve o resultado: cancelled | already_paid | not_found | failed. Pix e boleto criam uma assinatura recorrente
    na Asaas já no clique, então uma tentativa abandonada continuaria gerando cobranças e avisos de atraso.
    """
    if not provider_id:
        return "not_found"
    try:
        if method == "card":
            client.cancel_checkout(provider_id)
            return "cancelled"
        for payment in client.list_subscription_payments(provider_id):
            if str(payment.get("status") or "").upper() in ("RECEIVED", "CONFIRMED", "RECEIVED_IN_CASH"):
                return "already_paid"  # pago e o webhook ainda não chegou: não pode cancelar
        client.cancel_subscription(provider_id)
        return "cancelled"
    except AsaasNotFoundError:
        return "not_found"
    except AsaasError:
        return "failed"
