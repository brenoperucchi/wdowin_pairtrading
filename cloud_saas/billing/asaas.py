# -*- coding: utf-8 -*-
"""Cliente da API da Asaas e tradução dos eventos de webhook para ações internas de assinatura.

Os nomes de campos e de eventos seguem a documentação pública da Asaas (v3) e devem ser
confirmados no sandbox antes do go-live.
"""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Callable, Optional

import httpx

BASE_URLS = {
    "sandbox": "https://api-sandbox.asaas.com/v3/",
    "production": "https://www.asaas.com/api/v3/"  # a mesma já usada em produção no projeto contabil,
}


class AsaasError(Exception):
    pass


class AsaasAuthError(AsaasError):
    pass


class AsaasNotFoundError(AsaasError):
    pass


class AsaasValidationError(AsaasError):
    pass


def is_sandbox_key(api_key: str) -> bool:
    """Chave de produção traz `_prod_`; qualquer outra é tratada como sandbox (o lado seguro)."""
    return "_prod_" not in (api_key or "")


class AsaasClient:
    def __init__(
        self,
        api_key: str,
        sandbox: Optional[bool] = None,
        transport: Optional[httpx.BaseTransport] = None,
        timeout: float = 20.0,
        on_call: Optional[Callable[..., None]] = None,
    ) -> None:
        if not api_key:
            raise AsaasAuthError("Chave da Asaas não configurada (MW_ASAAS_API_KEY).")
        self._on_call = on_call   # registro de transmissão: (method, path, status, ms, request_body, response_body, error)
        self.sandbox = is_sandbox_key(api_key) if sandbox is None else bool(sandbox)
        if not self.sandbox and is_sandbox_key(api_key):
            raise AsaasAuthError("Ambiente de produção pedido com uma chave que não é de produção.")
        self._client = httpx.Client(
            base_url=BASE_URLS["sandbox" if self.sandbox else "production"],
            headers={"access_token": api_key, "Content-Type": "application/json", "User-Agent": "magicwalls-cloud"},
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, json_body: Optional[dict] = None, params: Optional[dict] = None) -> Any:
        started = time.monotonic()
        status, body, error = 0, {}, ""
        try:
            resp = self._client.request(method, path.lstrip("/"), json=json_body, params=params)
            status = resp.status_code
            try:
                body = resp.json() if resp.content else {}
            except ValueError:
                body = {}
            return self._interpret(status, body)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:200]
            raise
        finally:
            if self._on_call is not None:
                try:
                    self._on_call(method, path, status, int((time.monotonic() - started) * 1000), json_body, body, error)
                except Exception:
                    pass  # o registro nunca atrapalha a chamada

    @staticmethod
    def _interpret(status: int, body: Any) -> Any:
        if status in (200, 201):
            return body
        if status == 401:
            raise AsaasAuthError("Chave da Asaas inválida.")
        if status == 404:
            raise AsaasNotFoundError(_first_error(body) or "Não encontrado.")
        if status in (400, 422):
            raise AsaasValidationError(_first_error(body) or "Dados inválidos.")
        raise AsaasError(f"Asaas HTTP {status}: {str(body)[:200]}")

    def create_customer(
        self, name: str, email: str, cpf_cnpj: str, phone: str = "", external_reference: str = ""
    ) -> dict:
        body = {"name": name, "email": email, "cpfCnpj": cpf_cnpj, "externalReference": external_reference}
        if phone:
            body["mobilePhone"] = phone
        return self._request("POST", "customers", body)

    def find_customer_by_external_reference(self, external_reference: str) -> Optional[dict]:
        data = self._request("GET", "customers", params={"externalReference": external_reference, "limit": 1})
        rows = data.get("data") if isinstance(data, dict) else None
        return rows[0] if rows else None

    def create_checkout(self, body: dict) -> dict:
        return self._request("POST", "checkouts", body)

    def cancel_checkout(self, checkout_id: str) -> dict:
        return self._request("POST", f"checkouts/{checkout_id}/cancel")

    def create_subscription(
        self,
        customer_id: str,
        billing_type: str,
        value: float,
        next_due_date: str,
        cycle: str,
        description: str,
        external_reference: str,
    ) -> dict:
        body = {
            "customer": customer_id,
            "billingType": billing_type,
            "value": value,
            "nextDueDate": next_due_date,
            "cycle": cycle,
            "description": description,
            "externalReference": external_reference,
        }
        return self._request("POST", "subscriptions", body)

    def get_subscription(self, subscription_id: str) -> dict:
        return self._request("GET", f"subscriptions/{subscription_id}")

    def list_subscription_payments(self, subscription_id: str) -> list[dict]:
        data = self._request("GET", f"subscriptions/{subscription_id}/payments")
        return list(data.get("data") or []) if isinstance(data, dict) else []

    def cancel_subscription(self, subscription_id: str) -> dict:
        return self._request("DELETE", f"subscriptions/{subscription_id}")

    def check_credentials(self) -> None:
        """Chamada só de leitura para provar que a chave vale (o saldo não é lido nem devolvido)."""
        self._request("GET", "/finance/balance")

    def get_payment(self, payment_id: str) -> dict:
        return self._request("GET", f"payments/{payment_id}")


def _first_error(body: Any) -> str:
    errors = body.get("errors") if isinstance(body, dict) else None
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        return str(errors[0].get("description") or "")
    return ""


# ── Webhook ────────────────────────────────────────────────────────────────

# Evento da Asaas -> ação interna aceita pelo aplicador de eventos de cobrança.
_PAID = {"PAYMENT_CONFIRMED", "PAYMENT_RECEIVED"}
_OVERDUE = {"PAYMENT_OVERDUE"}
_CANCEL = {"SUBSCRIPTION_DELETED", "SUBSCRIPTION_INACTIVATED"}
_REFUND = {"PAYMENT_REFUNDED"}
_CHARGEBACK = {"PAYMENT_CHARGEBACK_REQUESTED"}


@dataclass(frozen=True)
class AsaasEvent:
    dedupe_key: str
    event_type: str
    action: str  # paid | past_due | canceled | refunded | chargeback | ignored
    payment_id: str
    subscription_id: str
    external_reference: str
    checkout_session: str = ""  # id do checkout hospedado (cartão): a Asaas não repassa o externalReference dele


def parse_asaas_event(payload: dict) -> AsaasEvent:
    event_type = str(payload.get("event") or "").strip().upper()
    payment = payload.get("payment") if isinstance(payload.get("payment"), dict) else {}
    sub = payload.get("subscription") if isinstance(payload.get("subscription"), dict) else {}
    payment_id = str(payment.get("id") or "")
    subscription_id = str(payment.get("subscription") or sub.get("id") or "")
    external_reference = str(payment.get("externalReference") or sub.get("externalReference") or "")

    if event_type in _PAID:
        action = "paid"
    elif event_type in _OVERDUE:
        action = "past_due"
    elif event_type in _CANCEL:
        action = "canceled"
    elif event_type in _REFUND:
        action = "refunded"
    elif event_type in _CHARGEBACK:
        action = "chargeback"
    else:
        action = "ignored"

    # CONFIRMED e RECEIVED chegam para o mesmo pagamento: a chave por pagamento evita estender o acesso duas vezes.
    if action == "paid" and payment_id:
        dedupe_key = f"paid:{payment_id}"
    else:
        dedupe_key = str(payload.get("id") or "") or f"{event_type}:{payment_id or subscription_id}:{payment.get('status', '')}"
    checkout_session = str(payment.get("checkoutSession") or sub.get("checkoutSession") or "")
    return AsaasEvent(dedupe_key, event_type, action, payment_id, subscription_id, external_reference, checkout_session)


def make_external_reference(user_id: int, plan: str) -> str:
    return f"mw:{int(user_id)}:{plan}"


def parse_external_reference(ref: str) -> Optional[tuple[int, str]]:
    parts = (ref or "").split(":")
    if len(parts) != 3 or parts[0] != "mw" or not parts[1].isdigit() or not parts[2]:
        return None
    return int(parts[1]), parts[2].lower()
