# -*- coding: utf-8 -*-
"""Catálogo de planos vendáveis. Preço e ciclo vêm de configuração, nunca do código.

Enquanto o preço de um plano não estiver definido (`price_cents` ausente), ele não pode ser vendido.
Configuração: `MW_PLANS_JSON`, por exemplo
  {"core": {"name": "CORE", "price_cents": 9700, "cycle": "MONTHLY"}}
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Optional

PAID_PLANS = ("core", "pro", "quant")
CYCLE_DAYS = {"MONTHLY": 30, "YEARLY": 365}


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    cycle: str = "MONTHLY"
    price_cents: Optional[int] = None

    @property
    def days(self) -> int:
        return CYCLE_DAYS.get(self.cycle, 30)

    @property
    def sellable(self) -> bool:
        return bool(self.price_cents and self.price_cents > 0)

    @property
    def value(self) -> Optional[float]:
        """Valor em reais, no formato que a Asaas espera."""
        return round(self.price_cents / 100, 2) if self.sellable else None


def load_catalog(plans_json: str = "") -> dict[str, Plan]:
    catalog = {key: Plan(key=key, name=key.upper()) for key in PAID_PLANS}
    raw = (plans_json or "").strip()
    if not raw:
        return catalog
    try:
        data = json.loads(raw)
    except ValueError:
        return catalog
    if not isinstance(data, dict):
        return catalog
    for key, spec in data.items():
        key = str(key).strip().lower()
        if key not in PAID_PLANS or not isinstance(spec, dict):
            continue
        cycle = str(spec.get("cycle") or "MONTHLY").strip().upper()
        if cycle not in CYCLE_DAYS:
            cycle = "MONTHLY"
        cents = spec.get("price_cents")
        cents = int(cents) if isinstance(cents, (int, float)) and not isinstance(cents, bool) and cents > 0 else None
        catalog[key] = Plan(key=key, name=str(spec.get("name") or key.upper())[:40], cycle=cycle, price_cents=cents)
    return catalog


FOUNDERS_LIMIT = 100
_ACTIVE_STATUSES = ("active", "past_due")


def founders_summary(customers: list[dict], limit: int = FOUNDERS_LIMIT) -> dict:
    """Lista de Fundadores: as `limit` primeiras assinaturas pagas pela Asaas.

    Conta quem tem plano pago ativo (ou com pagamento atrasado) assinado pela Asaas. Plano dado à mão pelo
    admin (sem gateway) e teste gratuito não contam. Só números: nada de dados de cliente sai daqui.
    """
    taken = sum(
        1
        for c in customers
        if str(c.get("plan") or "").lower() in PAID_PLANS
        and str(c.get("status") or "").lower() in _ACTIVE_STATUSES
        and str(c.get("gateway") or "").lower() == "asaas"
    )
    taken = min(taken, limit)
    return {"limit": limit, "taken": taken, "remaining": limit - taken, "open": taken < limit}
