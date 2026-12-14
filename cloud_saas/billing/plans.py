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
# Recursos do painel que cada plano liga ou desliga em Admin > Planos (uma permissão por item). O gráfico de Walls é a base
# de todos e não entra aqui. O admin tem todos, sempre.
ACCESS_FEATURES = (
    ("cockpit", "Cockpit"),
    ("xray", "Raio-X"),
    ("stat_arb", "Stat-Arb"),
    ("radar", "Radar Opções"),
    ("matador", "Matador"),
)
ACCESS_KEYS = tuple(k for k, _ in ACCESS_FEATURES)
# Padrão enquanto a tela Planos não escolheu: o Radar vale para todos (já era assim no modo manual) e o Quant tem tudo.
ACCESS_DEFAULT = {"core": ("radar",), "pro": ("radar",), "quant": ACCESS_KEYS}
ACCESS_DEFAULT_OTHER = ("radar",)  # trial e quem não está no catálogo
CYCLE_DAYS = {"MONTHLY": 30, "YEARLY": 365}
TAGLINE_MAX, FEATURE_MAX, FEATURES_MAX, PROMO_MAX = 120, 120, 8, 30


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    cycle: str = "MONTHLY"
    price_cents: Optional[int] = None
    enabled: bool = True           # desligado = fora da venda, mesmo com preço
    tagline: str = ""              # frase curta da vitrine
    features: tuple[str, ...] = ()  # itens da vitrine ("Walls de WIN e WDO no gráfico do dia")
    highlight: bool = False        # plano em destaque na vitrine
    promo_label: str = ""          # selo de promoção ("Black Friday"); só rótulo, o desconto vem depois
    access: tuple[str, ...] = ()   # recursos do painel liberados para o plano (ACCESS_KEYS); ver Admin > Planos

    @property
    def days(self) -> int:
        return CYCLE_DAYS.get(self.cycle, 30)

    @property
    def sellable(self) -> bool:
        return bool(self.enabled and self.price_cents and self.price_cents > 0)

    @property
    def value(self) -> Optional[float]:
        """Valor em reais, no formato que a Asaas espera."""
        return round(self.price_cents / 100, 2) if self.sellable else None


def _clean_access(raw, default: tuple[str, ...]) -> tuple[str, ...]:
    """Lista de recursos guardada, só com chaves conhecidas e na ordem do painel; sem lista guardada vale o padrão."""
    if not isinstance(raw, list):
        return tuple(default)
    return tuple(k for k in ACCESS_KEYS if k in raw)


def access_for_plan(plan: str, catalog) -> tuple[str, ...]:
    """Recursos que um plano libera. Admin: todos. Plano fora do catálogo (trial etc.): o padrão."""
    plan = str(plan or "").strip().lower()
    if plan == "admin":
        return ACCESS_KEYS
    if plan in catalog:
        return tuple(catalog[plan].access)
    return ACCESS_DEFAULT_OTHER


def load_catalog(plans_json: str = "") -> dict[str, Plan]:
    catalog = {key: Plan(key=key, name=key.upper(), access=ACCESS_DEFAULT.get(key, ACCESS_DEFAULT_OTHER)) for key in PAID_PLANS}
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
        feats = spec.get("features")
        catalog[key] = Plan(
            key=key, name=str(spec.get("name") or key.upper())[:40], cycle=cycle, price_cents=cents,
            enabled=spec.get("enabled") is not False,
            tagline=str(spec.get("tagline") or "")[:TAGLINE_MAX],
            features=tuple(str(f)[:FEATURE_MAX] for f in feats[:FEATURES_MAX]) if isinstance(feats, list) else (),
            highlight=spec.get("highlight") is True,
            promo_label=str(spec.get("promo_label") or "")[:PROMO_MAX],
            access=_clean_access(spec.get("access"), ACCESS_DEFAULT.get(key, ACCESS_DEFAULT_OTHER)),
        )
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
