# -*- coding: utf-8 -*-
"""Visão administrativa dos pagamentos: quem está pagando, quem não está e as cobranças de cada cliente.

Funções puras (sem rede nem banco): a regra de classificação fica testável e é a mesma para o SQLite e
para o Supabase. A tela é /admin/payments; os endpoints ficam em app.py sob /api/v1/admin/payments.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Iterable, Optional

from cloud_saas.billing.asaas import parse_asaas_event, parse_external_reference
from cloud_saas.billing.plans import CYCLE_DAYS, PAID_PLANS, Plan

# Categorias de cliente, na ordem em que a tela as lista.
CATEGORIES = (
    "paying",         # assinatura da Asaas ativa e dentro do prazo
    "overdue",        # pagamento em atraso (past_due) ou acesso vencido sem renovação
    "suspended",      # suspenso por reembolso, chargeback ou falta de pagamento
    "cancelled",      # cancelou a assinatura
    "trial",          # período de teste em andamento
    "trial_expired",  # teste vencido sem assinar
    "blocked",        # conta bloqueada (abuso)
    "manual",         # plano pago dado à mão pelo admin (cortesia), fora da Asaas
    "internal",       # administradores (plano admin)
    "other",          # sem assinatura nem teste
)
NOT_PAYING = ("overdue", "suspended", "cancelled", "trial_expired")


# Planos que a tela de Logins pode atribuir à mão. "admin" fica de fora de propósito.
ASSIGNABLE_PLANS = ("trial", "core", "pro", "quant")
MANUAL_GATEWAY = "manual"


def plan_change_block(category: str) -> str:
    """Motivo de não poder mudar o plano à mão (vazio se pode).

    Quem tem assinatura ativa na Asaas continua sendo cobrado: mudar o plano aqui não muda a cobrança e o
    próximo pagamento sobrescreveria a mudança. Administrador e conta bloqueada também ficam de fora.
    """
    if category in ("paying", "overdue"):
        return "ASAAS_ACTIVE"
    if category == "internal":
        return "ADMIN_PLAN"
    if category == "blocked":
        return "BLOCKED"
    return ""


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def classify_customer(row: dict[str, Any], now: Optional[datetime] = None) -> str:
    """Categoria do cliente. `row` traz o perfil e a assinatura (plan, status, expires_at, gateway, ...)."""
    now = now or datetime.now(timezone.utc)
    plan = str(row.get("plan") or "none").strip().lower()
    status = str(row.get("status") or "").strip().lower()
    gateway = str(row.get("gateway") or "").strip().lower()
    expires = _parse_dt(row.get("expires_at"))
    expired = expires is not None and expires <= now

    if row.get("is_blocked"):
        return "blocked"
    if plan == "admin":
        return "internal"

    on_asaas = gateway == "asaas" and (plan in PAID_PLANS or bool(row.get("external_sub_id")))
    if on_asaas:
        if status == "suspended":
            return "suspended"
        if status == "cancelled":
            return "cancelled"
        if status == "past_due" or expired:
            return "overdue"
        return "paying"

    if gateway == "manual" and plan in PAID_PLANS and not expired and status == "active":
        return "manual"

    is_trial = plan == "trial" or gateway.startswith("trial") or bool(row.get("trial_started_at"))
    if is_trial:
        return "trial_expired" if (expired or status in ("suspended", "cancelled")) else "trial"
    return "other"


def monthly_value(plan: Optional[Plan]) -> float:
    """Valor mensal equivalente do plano, em reais (anual dividido por 12). 0 se o plano não tem preço."""
    if plan is None or not plan.sellable:
        return 0.0
    months = max(1, round(CYCLE_DAYS.get(plan.cycle, 30) / 30))
    return round((plan.price_cents or 0) / 100 / months, 2)


def build_customer_rows(rows: Iterable[dict[str, Any]], catalog: dict[str, Plan], now: Optional[datetime] = None) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        category = classify_customer(r, now)
        plan = str(r.get("plan") or "none").strip().lower()
        out.append(
            {
                "user_id": r.get("user_id"),
                "email": r.get("email") or "",
                "full_name": r.get("full_name") or "",
                "plan": plan,
                "status": "blocked" if r.get("is_blocked") else str(r.get("status") or ""),
                "category": category,
                "expires_at": r.get("expires_at"),
                "gateway": r.get("gateway") or "",
                "has_subscription": bool(r.get("external_sub_id")) and str(r.get("gateway") or "") == "asaas",
                "plan_change_block": plan_change_block(category),
                "monthly_value": monthly_value(catalog.get(plan)) if category == "paying" else 0.0,
                "created_at": r.get("created_at"),
                "last_login_at": r.get("last_login_at"),
            }
        )
    return out


def summarize(customers: list[dict[str, Any]], events: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    counts = {c: 0 for c in CATEGORIES}
    mrr = 0.0
    for c in customers:
        counts[c["category"]] = counts.get(c["category"], 0) + 1
        mrr += float(c.get("monthly_value") or 0)
    event_counts: dict[str, int] = {}
    for e in events:
        key = str(e.get("status") or "")
        event_counts[key] = event_counts.get(key, 0) + 1
    return {
        "counts": counts,
        "total": len(customers),
        "paying": counts["paying"],
        "not_paying": sum(counts[c] for c in NOT_PAYING),
        "mrr": round(mrr, 2),
        "events": event_counts,
    }


def filter_customers(customers: list[dict[str, Any]], category: str = "", query: str = "") -> list[dict[str, Any]]:
    cat = (category or "").strip().lower()
    if cat == "not_paying":
        keep = set(NOT_PAYING)
    elif cat in CATEGORIES:
        keep = {cat}
    else:
        keep = set(CATEGORIES)
    q = (query or "").strip().lower()
    return [
        c for c in customers
        if c["category"] in keep and (not q or q in c["email"].lower() or q in c["full_name"].lower())
    ]


def map_charge(payment: dict[str, Any]) -> dict[str, Any]:
    """Cobrança da Asaas reduzida ao que a tela mostra. O link (invoiceUrl) é o que se reenvia ao cliente."""
    return {
        "id": str(payment.get("id") or ""),
        "status": str(payment.get("status") or ""),
        "billing_type": str(payment.get("billingType") or ""),
        "value": payment.get("value"),
        "due_date": payment.get("dueDate"),
        "payment_date": payment.get("paymentDate") or payment.get("clientPaymentDate"),
        "invoice_url": str(payment.get("invoiceUrl") or ""),
        "deleted": bool(payment.get("deleted")),
    }


def attribute_event(event: dict[str, Any], sub_to_user: dict[str, int], users: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Aviso de pagamento com o cliente e a cobrança identificados, e sem o corpo bruto.

    O cliente vem da referência externa (`mw:<id do usuário>:<plano>`) e, se ela não existir ou não for nossa,
    do id da assinatura. Sem nenhum dos dois, `user` fica nulo (ex.: cobrança criada fora do sistema).
    """
    payload = event.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            payload = {}
    payload = payload if isinstance(payload, dict) else {}
    ev = parse_asaas_event(payload)
    payment = payload.get("payment") if isinstance(payload.get("payment"), dict) else {}

    user_id: Optional[int] = None
    how = ""
    ref = parse_external_reference(ev.external_reference)
    if ref and ref[0] in users:
        user_id, how = ref[0], "reference"
    elif ev.subscription_id and ev.subscription_id in sub_to_user:
        user_id, how = sub_to_user[ev.subscription_id], "subscription"

    owner = users.get(user_id) if user_id is not None else None
    out = {k: v for k, v in event.items() if k != "payload"}
    out["user"] = (
        {"id": user_id, "email": owner.get("email") or "", "full_name": owner.get("full_name") or "", "matched_by": how}
        if owner else None
    )
    out["payment"] = {
        "id": ev.payment_id,
        "value": payment.get("value"),
        "billing_type": str(payment.get("billingType") or ""),
        "due_date": payment.get("dueDate"),
        "status": str(payment.get("status") or ""),
    }
    return out
