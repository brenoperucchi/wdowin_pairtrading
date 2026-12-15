# -*- coding: utf-8 -*-
"""Configuração da Asaas editável pelo painel (Pagamentos > Asaas).

Precedência: valor salvo no painel > variável de ambiente (`MW_ASAAS_*`, `MW_APP_BASE_URL`, `MW_PLANS_JSON`).
Assim o servidor continua funcionando com o `.env` e o painel passa a mandar assim que alguém salva algo.
A API lê o valor a cada uso (cache curto), então trocar a chave ou o token NÃO exige reiniciar o serviço.

Segredos (chave da API, token do webhook) ficam cifrados (Fernet) na tabela `billing_settings` e nunca voltam ao
navegador: o painel só recebe "configurada", a origem e os 4 últimos caracteres. A auditoria registra quem mudou o
quê, sem o valor.

Chave de cifra: `MW_SETTINGS_KEY` (Fernet, 32 bytes em base64). Sem ela, deriva do `MW_JWT_SECRET`. Trocar o
segredo de cifra invalida o que foi salvo no painel (o painel mostra o aviso e o `.env` volta a valer).
"""

from __future__ import annotations

import base64
import hashlib
import os
import json
import re
import threading
import time
from collections.abc import Mapping
from typing import Any, Iterator, Optional
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

from cloud_saas.billing.asaas import is_sandbox_key
from cloud_saas.billing.plans import ACCESS_FEATURES, ACCESS_KEYS, CYCLE_DAYS, FEATURE_MAX, FEATURES_MAX, PAID_PLANS, PROMO_MAX, TAGLINE_MAX, Plan, load_catalog

_PLAN_FIELDS = ("name", "cycle", "price_cents", "enabled", "tagline", "features", "highlight", "promo_label", "access")
SECRET_KEYS = ("asaas_api_key", "asaas_webhook_token")
PUBLIC_KEYS = ("app_base_url", "plans_json", "trial_days")
TRIAL_DAYS_MIN, TRIAL_DAYS_MAX = 1, 30
ALL_KEYS = SECRET_KEYS + PUBLIC_KEYS
# Instagram (Marketing > Configurações > Instagram): ficam na mesma tabela e com a mesma cifra, mas fora da tela da Asaas.
IG_SECRET_KEYS = ("meta_ig_token",)
IG_PUBLIC_KEYS = ("meta_ig_user_id",)
IG_KEYS = IG_SECRET_KEYS + IG_PUBLIC_KEYS
_IG_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-.]{40,800}$")

_CACHE_SEC = 3.0
_API_KEY_RE = re.compile(r"^\$aact_[A-Za-z0-9_\-:=.$]{20,}$")
_MIN_TOKEN_LEN = 24
_MIN_PRICE_CENTS = 500       # R$ 5,00: abaixo disso é erro de digitação (a Asaas recusa menos de R$ 5 em boleto/Pix)
_MAX_PRICE_CENTS = 1_000_000  # R$ 10.000,00 por ciclo


class SettingsError(ValueError):
    """Valor recusado (mensagem em português, pronta para o painel)."""


def _derive_fernet_key(settings_key: str, jwt_secret: str) -> tuple[bytes, str]:
    raw = (settings_key or "").strip()
    if raw:
        try:
            Fernet(raw.encode("utf-8"))
            return raw.encode("utf-8"), "chave própria (MW_SETTINGS_KEY)"
        except Exception:
            pass  # valor inválido: cai na derivação, e o painel mostra a origem
    digest = hashlib.sha256(("mw-billing-settings|" + (jwt_secret or "")).encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest), "derivada do segredo de sessão (defina MW_SETTINGS_KEY)"


_DEV_KEY_ROW = "_dev_cipher_key"


def _dev_key_from_db(db: Any) -> bytes:
    """Chave de cifra de desenvolvimento, guardada no próprio banco (tudo fica em um lugar só).

    Só vale quando não há MW_SETTINGS_KEY e o segredo de sessão é efêmero (dev-jwt-*): sem isso o que foi
    salvo ficaria ilegível a cada reinício. Nunca aparece na tela. Em produção use MW_SETTINGS_KEY.
    """
    try:
        row = db.get_billing_settings().get(_DEV_KEY_ROW)
        if row and row.get("value"):
            data = str(row["value"]).strip().encode("utf-8")
            Fernet(data)
            return data
    except Exception:
        pass
    data = Fernet.generate_key()
    db.put_billing_setting(_DEV_KEY_ROW, data.decode("utf-8"), False, "sistema")
    return data


def last4(value: str) -> str:
    v = (value or "").strip()
    return v[-4:] if len(v) >= 4 else ""


class BillingSettings:
    def __init__(self, db: Any, cfg: Any) -> None:
        self._db = db
        self._cfg = cfg
        key, self.crypto_origin = _derive_fernet_key(getattr(cfg, "settings_key", ""), getattr(cfg, "jwt_secret", ""))
        if self.crypto_origin.startswith("derivada") and str(getattr(cfg, "jwt_secret", "")).startswith("dev-jwt-"):
            # Desenvolvimento: o segredo de sessão muda a cada subida e o que foi salvo ficaria ilegível.
            # Gera a chave uma vez e guarda no banco, para o salvo sobreviver a reinícios.
            key, self.crypto_origin = _dev_key_from_db(db), "guardada no banco (desenvolvimento)"
        self._fernet = Fernet(key)
        self._lock = threading.Lock()
        self._cache: Optional[tuple[float, dict[str, dict[str, Any]]]] = None
        self._catalog_cache: tuple[str, dict[str, Plan]] = ("", {})
        self.decrypt_errors: set[str] = set()

    # ── leitura ────────────────────────────────────────────────────────────────

    def invalidate(self) -> None:
        with self._lock:
            self._cache = None

    def _rows(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            if self._cache and now - self._cache[0] < _CACHE_SEC:
                return self._cache[1]
        try:
            rows = self._db.get_billing_settings()
        except Exception:
            # banco fora do ar: segue com o último valor conhecido (ou só o ambiente) em vez de derrubar a cobrança
            with self._lock:
                return self._cache[1] if self._cache else {}
        with self._lock:
            self._cache = (now, rows)
        return rows

    def _env_value(self, key: str) -> str:
        c = self._cfg
        return {
            "asaas_api_key": getattr(c, "asaas_api_key", ""),
            "asaas_webhook_token": getattr(c, "asaas_webhook_token", ""),
            "app_base_url": getattr(c, "app_base_url", ""),
            "plans_json": getattr(c, "plans_json", ""),
            "trial_days": str(getattr(c, "trial_days", "") or ""),
            "meta_ig_token": os.environ.get("MW_META_IG_TOKEN", "").strip(),
            "meta_ig_user_id": os.environ.get("MW_META_IG_USER_ID", "").strip(),
        }.get(key, "") or ""

    def _panel_value(self, key: str) -> str:
        row = self._rows().get(key)
        if not row or not str(row.get("value") or ""):
            return ""
        raw = str(row["value"])
        if not row.get("is_secret"):
            return raw
        try:
            value = self._fernet.decrypt(raw.encode("utf-8")).decode("utf-8")
            self.decrypt_errors.discard(key)
            return value
        except (InvalidToken, ValueError):
            self.decrypt_errors.add(key)
            return ""  # ilegível com a chave atual: o ambiente volta a valer e o painel avisa

    def get(self, key: str) -> str:
        return self._panel_value(key) or self._env_value(key)

    def source(self, key: str) -> str:
        if self._panel_value(key):
            return "painel"
        return "ambiente" if self._env_value(key) else ""

    @property
    def api_key(self) -> str:
        return self.get("asaas_api_key")

    @property
    def webhook_token(self) -> str:
        return self.get("asaas_webhook_token")

    @property
    def app_base_url(self) -> str:
        return (self.get("app_base_url") or "http://127.0.0.1:8101").rstrip("/")

    @property
    def trial_days(self) -> int:
        """Dias do teste grátis aberto ao público (tela Planos); sem valor no painel vale o ambiente."""
        try:
            return max(TRIAL_DAYS_MIN, min(TRIAL_DAYS_MAX, int(self.get("trial_days"))))
        except (TypeError, ValueError):
            return 7

    def catalog(self) -> dict[str, Plan]:
        raw = self.get("plans_json")
        with self._lock:
            if self._catalog_cache[0] == raw and self._catalog_cache[1]:
                return self._catalog_cache[1]
        built = load_catalog(raw)
        with self._lock:
            self._catalog_cache = (raw, built)
        return built

    def environment(self) -> Optional[str]:
        key = self.api_key
        if not key:
            return None
        return "sandbox" if is_sandbox_key(key) else "production"

    # ── escrita ────────────────────────────────────────────────────────────────

    @staticmethod
    def validate(key: str, value: str) -> str:
        v = (value or "").strip()
        if key == "asaas_api_key":
            if not _API_KEY_RE.match(v):
                raise SettingsError("A chave da Asaas começa com $aact_ e não pode ter espaços. Copie de novo no painel da Asaas.")
        elif key == "asaas_webhook_token":
            if len(v) < _MIN_TOKEN_LEN or re.search(r"\s", v):
                raise SettingsError(f"O token do webhook precisa ter ao menos {_MIN_TOKEN_LEN} caracteres e nenhum espaço.")
        elif key == "app_base_url":
            u = urlparse(v)
            local = (u.hostname or "") in ("localhost", "127.0.0.1", "::1")
            if u.scheme not in ("https", "http") or not u.netloc or (u.scheme == "http" and not local):
                raise SettingsError("O endereço do site precisa ser https (http só vale para localhost).")
            v = f"{u.scheme}://{u.netloc}".rstrip("/")
        elif key == "plans_json":
            v = BillingSettings._normalize_plans(v)
        elif key == "trial_days":
            if not re.fullmatch(r"\d{1,3}", v) or not (TRIAL_DAYS_MIN <= int(v) <= TRIAL_DAYS_MAX):
                raise SettingsError(f"O teste grátis precisa ter de {TRIAL_DAYS_MIN} a {TRIAL_DAYS_MAX} dias.")
            v = str(int(v))
        elif key == "meta_ig_token":
            if not _IG_TOKEN_RE.match(v):
                raise SettingsError("O token do Instagram não pode ter espaços nem quebras de linha e precisa estar completo (copie de novo).")
        elif key == "meta_ig_user_id":
            if not re.fullmatch(r"\d{5,25}", v):
                raise SettingsError("O ID da conta do Instagram tem só números (ex.: 17841422373577562).")
        else:
            raise SettingsError("Campo desconhecido.")
        return v

    @staticmethod
    def _normalize_plans(raw: str) -> str:
        try:
            data = json.loads(raw)
        except ValueError:
            raise SettingsError("Os planos precisam estar em JSON válido.")
        if not isinstance(data, dict) or not data:
            raise SettingsError("Informe ao menos um plano.")
        out: dict[str, dict[str, Any]] = {}
        for key, spec in data.items():
            k = str(key).strip().lower()
            if k not in PAID_PLANS:
                raise SettingsError(f"Plano desconhecido: {key}. Use {', '.join(PAID_PLANS)}.")
            if not isinstance(spec, dict):
                raise SettingsError(f"Plano {k}: formato inválido.")
            cents = spec.get("price_cents")
            entry: dict[str, Any] = {}
            if cents is not None:
                if isinstance(cents, bool) or not isinstance(cents, (int, float)) or int(cents) != cents:
                    raise SettingsError(f"Plano {k}: o preço precisa ser um valor em centavos inteiro.")
                cents = int(cents)
                if not (_MIN_PRICE_CENTS <= cents <= _MAX_PRICE_CENTS):
                    raise SettingsError(f"Plano {k}: o preço deve ficar entre R$ 5,00 e R$ 10.000,00.")
            cycle = str(spec.get("cycle") or "MONTHLY").strip().upper()
            if cycle not in CYCLE_DAYS:
                raise SettingsError(f"Plano {k}: ciclo inválido ({cycle}).")
            entry = {"name": str(spec.get("name") or k.upper()).strip()[:40] or k.upper(), "cycle": cycle}
            if cents is not None:
                entry["price_cents"] = cents
            if spec.get("enabled") is False:
                entry["enabled"] = False
            tagline = str(spec.get("tagline") or "").strip()
            if len(tagline) > TAGLINE_MAX:
                raise SettingsError(f"Plano {k}: a frase da vitrine passa de {TAGLINE_MAX} caracteres.")
            if tagline:
                entry["tagline"] = tagline
            feats = spec.get("features")
            if feats is not None:
                if not isinstance(feats, list):
                    raise SettingsError(f"Plano {k}: os itens precisam ser uma lista.")
                feats = [str(f).strip() for f in feats if str(f).strip()]
                if len(feats) > FEATURES_MAX or any(len(f) > FEATURE_MAX for f in feats):
                    raise SettingsError(f"Plano {k}: no máximo {FEATURES_MAX} itens de até {FEATURE_MAX} caracteres.")
                if feats:
                    entry["features"] = feats
            if spec.get("highlight") is True:
                entry["highlight"] = True
            acc = spec.get("access")
            if acc is not None:
                if not isinstance(acc, list) or any(a not in ACCESS_KEYS for a in acc):
                    raise SettingsError(f"Plano {k}: recursos inválidos. Use {', '.join(ACCESS_KEYS)}.")
                entry["access"] = [a for a in ACCESS_KEYS if a in acc]   # lista vazia é válida: o plano só tem o gráfico de Walls
            promo = str(spec.get("promo_label") or "").strip()
            if len(promo) > PROMO_MAX:
                raise SettingsError(f"Plano {k}: o selo de promoção passa de {PROMO_MAX} caracteres.")
            if promo:
                entry["promo_label"] = promo
            out[k] = entry
        return json.dumps(out, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

    # ── planos (tela Planos) ───────────────────────────────────────────────────

    def plans_spec(self) -> dict[str, dict[str, Any]]:
        """O que está guardado para cada plano (já normalizado), incluindo plano sem preço."""
        try:
            data = json.loads(self.get("plans_json") or "{}")
        except ValueError:
            return {}
        return {k: dict(v) for k, v in data.items() if k in PAID_PLANS and isinstance(v, dict)} if isinstance(data, dict) else {}

    def update_plan(self, key: str, patch: dict[str, Any], actor: str) -> None:
        """Muda só os campos enviados de um plano. `price_cents: null` tira o preço (fora da venda)."""
        k = str(key).strip().lower()
        if k not in PAID_PLANS:
            raise SettingsError(f"Plano desconhecido: {key}. Use {', '.join(PAID_PLANS)}.")
        specs = self.plans_spec()
        merged = {**specs.get(k, {}), **{f: v for f, v in patch.items() if f in _PLAN_FIELDS}}
        if merged.get("price_cents") is None:
            merged.pop("price_cents", None)
        specs[k] = merged
        if merged.get("highlight") is True:
            for other in specs:
                if other != k:
                    specs[other].pop("highlight", None)   # só um plano em destaque
        self.save("plans_json", json.dumps(specs), actor)

    def reset_plan(self, key: str, actor: str) -> None:
        """Remove o plano: sai da venda e perde preço e textos da vitrine."""
        k = str(key).strip().lower()
        if k not in PAID_PLANS:
            raise SettingsError(f"Plano desconhecido: {key}.")
        specs = self.plans_spec()
        specs.pop(k, None)
        if specs:
            self.save("plans_json", json.dumps(specs), actor)
        else:
            self.clear("plans_json", actor)

    def save(self, key: str, value: str, actor: str) -> None:
        clean = self.validate(key, value)
        secret = key in SECRET_KEYS or key in IG_SECRET_KEYS
        stored = self._fernet.encrypt(clean.encode("utf-8")).decode("utf-8") if secret else clean
        self._db.put_billing_setting(key, stored, secret, actor)
        self._db.add_billing_settings_audit(key, "alterada", actor, f"final {last4(clean)}" if secret else "")
        self.invalidate()

    def clear(self, key: str, actor: str) -> None:
        if key not in ALL_KEYS and key not in IG_KEYS:
            raise SettingsError("Campo desconhecido.")
        self._db.delete_billing_setting(key)
        self._db.add_billing_settings_audit(key, "removida", actor, "volta a valer o ambiente do servidor")
        self.invalidate()

    def instagram_view(self) -> dict[str, Any]:
        """Instagram para a tela de configurações: o token nunca volta, só se existe, de onde vem e os 4 últimos caracteres."""
        token = self.get("meta_ig_token")
        return {
            "token": {"configured": bool(token), "source": self.source("meta_ig_token"), "last4": last4(token)},
            "user_id": {"configured": bool(self.get("meta_ig_user_id")), "source": self.source("meta_ig_user_id"), "value": self.get("meta_ig_user_id")},
            "unreadable": [k for k in IG_KEYS if k in self.decrypt_errors],
        }

    # ── visão para o painel ────────────────────────────────────────────────────

    def view(self) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        for key in SECRET_KEYS:
            val = self.get(key)
            fields[key] = {"configured": bool(val), "source": self.source(key), "last4": last4(val)}
        for key in PUBLIC_KEYS:
            fields[key] = {"configured": bool(self.get(key)), "source": self.source(key), "value": self.get(key)}
        plans = {
            p.key: plan_view(p) for p in self.catalog().values()
        }
        return {
            "fields": fields,
            "plans": plans,
            "environment": self.environment(),
            "crypto": self.crypto_origin,
            "unreadable": sorted(self.decrypt_errors),
            "webhook_url": f"{self.app_base_url}/webhooks/asaas",
        }


def plan_view(p: Plan) -> dict[str, Any]:
    """Plano como o painel e a vitrine enxergam."""
    return {
        "key": p.key, "name": p.name, "cycle": p.cycle, "price_cents": p.price_cents, "sellable": p.sellable,
        "enabled": p.enabled, "tagline": p.tagline, "features": list(p.features),
        "highlight": p.highlight, "promo_label": p.promo_label, "access": list(p.access),
    }


class LiveCatalog(Mapping):
    """Catálogo de planos que acompanha o painel: lê a configuração atual a cada acesso."""

    def __init__(self, settings: BillingSettings) -> None:
        self._s = settings

    def __getitem__(self, key: str) -> Plan:
        return self._s.catalog()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._s.catalog())

    def __len__(self) -> int:
        return len(self._s.catalog())
