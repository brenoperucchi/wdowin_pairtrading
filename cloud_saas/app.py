# -*- coding: utf-8 -*-
"""
API Cloud SaaS da MagicWalls (FastAPI).

Responsável por:
- Ingestão Push autenticada por HMAC-SHA256 (com failover Primary -> Hot Standby)
- Entrega de snapshots sanitizados diretamente do cache em memória / Upstash Redis
- Server-Side Entitlements (trial/core < pro < quant < admin)
- Anti-Rateio em 4 Camadas (Sessão Única 401 SESSION_REPLACED, Detector de Abuso,
  dados de Watermark Forense, Verificação de Licença MT5 Tier QUANT)
- Webhooks de Billing e Backoffice Admin
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import asyncio
import gzip
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from cloud_saas.billing.asaas import (
    AsaasAuthError,
    AsaasClient,
    AsaasError,
    AsaasNotFoundError,
    is_sandbox_key,
    parse_asaas_event,
    parse_external_reference,
)
from cloud_saas.billing.admin_view import (
    ASSIGNABLE_PLANS, MANUAL_GATEWAY, attribute_event, build_customer_rows, filter_customers, map_charge, plan_change_block, summarize,
)
from cloud_saas.billing.checkout import (
    METHODS as CHECKOUT_METHODS,
    CheckoutError,
    cancel_pending_attempt,
    start_checkout,
)
from cloud_saas.billing.plans import ACCESS_FEATURES, FOUNDERS_LIMIT, PAID_PLANS, access_for_plan, founders_summary
from cloud_saas.billing.transmissions import TransmissionRecorder, dump, parse_row, safe_headers
from cloud_saas.billing.settings import ALL_KEYS, SECRET_KEYS, BillingSettings, LiveCatalog, SettingsError, last4, plan_view
from cloud_saas.config import Settings
from cloud_saas.database import brt_today_str, compute_days_left, create_database, utc_today_str
from cloud_saas.marketing import register_marketing
from cloud_saas.marketing.captions_route import register_captions
from cloud_saas.perf import register_perf
from cloud_saas.security import (
    canonicalize_email,
    create_access_token,
    decode_access_token,
    is_disposable_email_domain,
    is_valid_email,
    normalize_br_phone,
    notify_admin_telegram,
    sign_mt5_license,
    verify_password,
    verify_push_signature,
    verify_turnstile_token,
    verify_webhook_signature,
)
from cloud_saas.store import create_store

PLAN_RANK = {
    "none": 0,
    "trial": 1,
    "core": 1,
    "pro": 2,
    "quant": 3,
    "admin": 4,
}


class ApiRuleError(Exception):
    def __init__(self, status_code: int, code: str, detail: str) -> None:
        self.status_code = status_code
        self.code = code
        self.detail = detail
        super().__init__(detail)


class LoginRequest(BaseModel):
    email: str
    password: str
    device_fp: str = "browser-default"


class AcceptTermsRequest(BaseModel):
    terms_version: str = ""


class AdminUpsertUserRequest(BaseModel):
    email: str
    password: Optional[str] = None
    full_name: str = ""
    cpf_masked: str = ""
    plan: str = "core"
    status: str = "active"
    days: Optional[int] = 30
    expires_at: Optional[str] = None
    mt5_account_login: Optional[int] = None
    mt5_license_token: Optional[str] = None
    terms_version: Optional[str] = None


class TrialRegisterRequest(BaseModel):
    full_name: str
    email: str
    phone: str
    password: str
    accept_terms: bool = False
    terms_version: str = ""
    device_fp: str = "browser-default"
    turnstile_token: str = ""
    invite_code: str = ""
    utm_source: str = ""
    utm_medium: str = ""
    utm_campaign: str = ""
    ref: str = ""


class SignupRequest(BaseModel):
    """Cadastro de quem vai assinar (wizard de assinatura). Não depende do modo nem da capacidade do teste grátis."""
    full_name: str
    email: str
    phone: str
    password: str
    accept_terms: bool = False
    terms_version: str = ""
    device_fp: str = "browser-default"
    plan: str = ""
    utm_source: str = ""
    utm_medium: str = ""
    utm_campaign: str = ""
    ref: str = ""


class WaitlistRequest(BaseModel):
    full_name: str = ""
    email: str
    phone: str = ""
    turnstile_token: str = ""
    source: str = "waitlist"
    utm_source: str = ""
    utm_medium: str = ""
    utm_campaign: str = ""
    ref: str = ""


class ConversionIntentRequest(BaseModel):
    email: str = ""
    phone: str = ""
    note: str = ""


class AsaasSettingsBody(BaseModel):
    asaas_api_key: Optional[str] = None
    asaas_webhook_token: Optional[str] = None
    app_base_url: Optional[str] = None
    plans: Optional[dict[str, Any]] = None
    confirm_production: bool = False


class PlanPatch(BaseModel):
    """Campos de um plano na tela Planos. Só o que vier é alterado; `price_cents: null` tira o preço."""
    name: Optional[str] = None
    cycle: Optional[str] = None
    price_cents: Optional[int] = None
    enabled: Optional[bool] = None
    tagline: Optional[str] = None
    features: Optional[list[str]] = None
    highlight: Optional[bool] = None
    promo_label: Optional[str] = None
    access: Optional[list[str]] = None


class TrialDaysBody(BaseModel):
    days: int


class CheckoutRequest(BaseModel):
    plan: str
    method: str = "card"
    cpf_cnpj: str = ""


class AdminInviteRequest(BaseModel):
    code: str
    label: str = ""
    trial_days: int = 15
    max_uses: Optional[int] = None
    expires_at: Optional[str] = None
    is_active: bool = True


class AdminExtendTrialRequest(BaseModel):
    days: int = 15


class AdminChangePlanRequest(BaseModel):
    plan: str
    days: int = 30
    reason: str = ""


def _parse_iso_utc(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    s = str(raw).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _extract_client_ip(request: Request) -> str:
    cf_ip = request.headers.get("cf-connecting-ip", "").strip()
    if cf_ip:
        return cf_ip
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _sanitize_user_public(user: dict[str, Any], terms_version_req: str, access: Optional[list[str]] = None) -> dict[str, Any]:
    plan = (user.get("plan") or "none").lower()
    expires_at = user.get("expires_at")
    return {
        "id": user["id"],
        "email": user["email"],
        "full_name": user.get("full_name") or "",
        "phone": user.get("phone") or "",
        "plan": user.get("plan") or "none",
        "is_trial": plan == "trial",
        "trial_days_left": compute_days_left(expires_at),
        "status": user.get("status") or "suspended",
        "expires_at": expires_at,
        "terms_version": user.get("terms_version") or "",
        "terms_accepted": bool(user.get("terms_version") == terms_version_req and user.get("terms_accepted_at")),
        "required_terms_version": terms_version_req,
        "watermark_label": f"{user['email']} · UID:{user['id']}",
        "mt5_account_login": user.get("mt5_account_login"),
        "access": list(access or []),   # recursos do painel liberados (Cockpit, Raio-X, Stat-Arb, Radar, Matador): Admin > Planos
    }


def _check_subscription_access(user: dict[str, Any]) -> None:
    status = (user.get("status") or "suspended").lower()
    plan = (user.get("plan") or "none").lower()
    if status == "blocked":
        raise ApiRuleError(403, "ACCOUNT_ABUSE_BLOCKED", "Conta bloqueada preventivamente por excesso de trocas de dispositivo.")
    if status not in ("active", "past_due") or plan == "none":
        raise ApiRuleError(403, "SUBSCRIPTION_INACTIVE", "Assinatura inativa ou suspensa.")
    exp = _parse_iso_utc(user.get("expires_at"))
    if exp is not None and datetime.now(timezone.utc) > exp:
        if plan == "trial":
            raise ApiRuleError(403, "TRIAL_EXPIRED", "Seu período de teste de 15 dias foi encerrado.")
        raise ApiRuleError(403, "SUBSCRIPTION_INACTIVE", "Assinatura expirada.")



HEALTH_STALE_SEC = 120

# Códigos de _check_subscription_access que ainda podem fazer login (sessão restrita às rotas de assinatura).
_RESTRICTED_LOGIN_CODES = {"TRIAL_EXPIRED", "SUBSCRIPTION_INACTIVE"}


def _read_health_file(name: str, *, public: bool) -> dict:
    """Lê o arquivo de saúde gravado pelo coletor (escrita atômica) em MW_HEALTH_DIR (padrão /data).

    Se o arquivo faltar, estiver ilegível ou tiver `generated_at` com mais de 120 s, devolve status `unknown`
    (isso também denuncia o coletor parado). No retorno público remove qualquer `detail` dos componentes.
    """
    unknown = {
        "schema": 1,
        "generated_at": None,
        "market_open": None,
        "status": "unknown",
        "summary": "coletor de saúde sem atualizar",
        "components": {},
    }
    path = Path(os.environ.get("MW_HEALTH_DIR", "/data")) / name
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        generated = datetime.strptime(str(data["generated_at"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (OSError, ValueError, KeyError, TypeError):
        return unknown
    if not isinstance(data.get("components"), dict):
        return unknown
    age = (datetime.now(timezone.utc) - generated).total_seconds()
    if age > HEALTH_STALE_SEC:
        stale = dict(unknown)
        stale["generated_at"] = data.get("generated_at")
        return stale
    if public:
        data = dict(data)
        data["components"] = {
            k: {kk: vv for kk, vv in v.items() if kk != "detail"} if isinstance(v, dict) else v
            for k, v in data["components"].items()
        }
    return data

# Quantas sessões simultâneas uma conta admin pode ter (painel, testes, celular). Passou disso, a mais antiga sai.
_ADMIN_MAX_SESSIONS = 10


def _session_ids(sess: dict) -> list:
    """Sessões válidas de um registro "sess:{user}": a lista "sids" (admin) ou só o "sid" (usuário comum)."""
    sids = sess.get("sids")
    if sids:
        return list(sids)
    return [sess["sid"]] if sess.get("sid") else []


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    cfg = settings or Settings.from_env()
    db = create_database(cfg)
    store = create_store(cfg)

    app = FastAPI(title="MagicWalls SaaS Cloud API", version="1.0.0")
    app.state.settings = cfg
    app.state.db = db
    app.state.store = store

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["ETag"],
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    hb_db_last: dict[str, tuple[float, str]] = {}

    def _get_cached_user(user_id: int) -> Optional[dict[str, Any]]:
        uid = int(user_id)
        cache_key = f"user:{uid}"
        cached = store.get_json(cache_key)
        if isinstance(cached, dict) and cached.get("id") == uid:
            return cached
        u = db.get_user_by_id(uid)
        if u is not None:
            store.set_json(cache_key, u, ttl_sec=30)
        return u

    def _invalidate_user_cache(user_id: Optional[int]) -> None:
        if user_id is not None:
            store.delete(f"user:{int(user_id)}")

    def _invalidate_trial_config_cache() -> None:
        store.delete("public:trial_config")

    def _bump_ip_rate_limit(prefix: str, ip: str, limit: int, window_sec: int = 3600) -> bool:
        key = f"{prefix}:{ip or 'unknown'}"
        raw = store.get_json(key)
        count = int(raw.get("count") or 0) if isinstance(raw, dict) else 0
        if count >= limit:
            return False
        store.set_json(key, {"count": count + 1}, ttl_sec=window_sec)
        return True

    def _record_heartbeat(producer_id: str, role: str, payload_bytes: int, status: str) -> None:
        now = time.time()
        last = hb_db_last.get(producer_id)
        if (
            db.backend_name == "sqlite"
            or last is None
            or last[1] != status
            or (now - last[0]) >= 60.0
        ):
            db.update_producer_heartbeat(producer_id, role, payload_bytes, status)
            hb_db_last[producer_id] = (now, status)

    def _store_snapshot_with_etag(tier: str, ep_name: str, ep_val: Any, ttl: int) -> None:
        raw = json.dumps(ep_val, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        store.set_bytes(f"snap:{tier}:{ep_name}", raw, ttl_sec=ttl)
        etag = hashlib.blake2b(raw, digest_size=12).hexdigest()
        store.set_bytes(f"etag:{tier}:{ep_name}", etag.encode("ascii"), ttl_sec=ttl)
        if ep_name.startswith("etapa1_day_"):
            store.set_bytes("snap:has_backfill", b"1", ttl_sec=ttl)

    def _etag_response(request: Request, cache_key: str, etag_key: str) -> Optional[Response]:
        raw = store.get_bytes(cache_key)
        if raw is None:
            return None
        etag_b = store.get_bytes(etag_key)
        etag_val = etag_b.decode("ascii") if etag_b else hashlib.blake2b(raw, digest_size=12).hexdigest()
        etag_hdr = f'"{etag_val}"'
        if_none_match = (request.headers.get("if-none-match") or "").strip()
        if if_none_match:
            for raw_tok in if_none_match.split(","):
                tok = raw_tok.strip()
                if tok.startswith("W/"):
                    tok = tok[2:].strip()
                tok = tok.strip('"')
                if tok == etag_val:
                    return Response(
                        status_code=304,
                        headers={"ETag": etag_hdr, "Cache-Control": "private, no-cache"},
                    )
        return Response(
            content=raw,
            media_type="application/json",
            headers={"ETag": etag_hdr, "Cache-Control": "private, no-cache"},
        )

    @app.exception_handler(ApiRuleError)
    async def api_rule_error_handler(_request: Request, exc: ApiRuleError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"ok": False, "code": exc.code, "detail": exc.detail},
        )

    def _require_admin(x_admin_key: str = Header(default="", alias="X-Admin-Key")):
        if not x_admin_key or not hmac.compare_digest(x_admin_key, cfg.admin_api_key):
            raise ApiRuleError(401, "ADMIN_UNAUTHORIZED", "Chave administrativa inválida.")

    def _make_auth_dep(min_plan: Optional[str] = None, require_terms: bool = True, check_subscription: bool = True):
        def _dep(
            request: Request,
            authorization: str = Header(default=""),
        ) -> dict[str, Any]:
            if not authorization.lower().startswith("bearer "):
                raise ApiRuleError(401, "UNAUTHENTICATED", "Token de autenticação ausente.")
            token = authorization[7:].strip()
            payload = decode_access_token(cfg.jwt_secret, token)
            if not payload or not payload.get("sub") or not payload.get("sid"):
                raise ApiRuleError(401, "UNAUTHENTICATED", "Token inválido ou expirado.")

            try:
                user_id = int(payload["sub"])
            except ValueError:
                raise ApiRuleError(401, "UNAUTHENTICATED", "Token malformado.")

            user = _get_cached_user(user_id)
            if not user:
                raise ApiRuleError(401, "UNAUTHENTICATED", "Usuário não encontrado.")

            # Anti-Rateio Camada 1: Sessão Única no Cache/RAM (com re-hidratação automática do DB)
            active_sess = store.get_json(f"sess:{user_id}")
            if active_sess is None:
                db_sess = db.get_active_session(user_id)
                if db_sess and db_sess.get("session_id"):
                    active_sess = {
                        "sid": db_sess["session_id"],
                        "ip": db_sess.get("ip", ""),
                        "device_fp": db_sess.get("device_fp", ""),
                    }
                    store.set_json(f"sess:{user_id}", active_sess, ttl_sec=cfg.jwt_ttl_sec)
            # Usuário comum: uma sessão só (a mais nova). Conta admin: até _ADMIN_MAX_SESSIONS ao mesmo tempo, guardadas em "sids".
            if not active_sess or payload["sid"] not in _session_ids(active_sess):
                raise ApiRuleError(401, "SESSION_REPLACED", "Acesso iniciado em outro dispositivo.")

            if check_subscription:
                _check_subscription_access(user)
            elif (user.get("status") or "").lower() == "blocked":
                # Quem vai assinar pode estar com trial vencido ou plano suspenso, mas conta bloqueada por abuso não.
                raise ApiRuleError(403, "ACCOUNT_ABUSE_BLOCKED", "Conta bloqueada preventivamente por excesso de trocas de dispositivo.")

            if require_terms and user.get("terms_version") != cfg.terms_version:
                raise ApiRuleError(403, "TERMS_NOT_ACCEPTED", "É obrigatório aceitar os Termos de Uso CVM/LGPD.")

            if min_plan:
                u_rank = PLAN_RANK.get((user.get("plan") or "none").lower(), 0)
                req_rank = PLAN_RANK.get(min_plan.lower(), 99)
                if u_rank < req_rank:
                    raise ApiRuleError(
                        403,
                        "PLAN_UPGRADE_REQUIRED",
                        f"Recurso exclusivo do plano {min_plan.upper()} ou superior.",
                    )

            request.state.session_id = payload["sid"]
            return user

        return _dep

    def _pub_user(u: dict[str, Any]) -> dict[str, Any]:
        """Usuário como o front enxerga, com os recursos que o plano libera (admin: todos; demais: Admin > Planos)."""
        return _sanitize_user_public(u, cfg.terms_version, access=list(access_for_plan(u.get("plan"), plan_catalog)))

    auth_any_no_terms = _make_auth_dep(min_plan=None, require_terms=False)
    # Para assinar: aceita trial vencido e plano suspenso, que as outras dependências recusariam.
    auth_billing = _make_auth_dep(min_plan=None, require_terms=True, check_subscription=False)
    # Só a sessão: aceitar termos e sair precisam funcionar também para quem está restrito (termos podem mudar de versão).
    auth_session_only = _make_auth_dep(min_plan=None, require_terms=False, check_subscription=False)
    auth_core = _make_auth_dep(min_plan="core", require_terms=True)
    auth_pro = _make_auth_dep(min_plan="pro", require_terms=True)
    auth_admin = _make_auth_dep(min_plan="admin", require_terms=True)

    def _admin_key_or_session(
        request: Request,
        x_admin_key: str = Header(default="", alias="X-Admin-Key"),
        authorization: str = Header(default=""),
    ) -> str:
        """Operações administrativas: chave (scripts) OU login com plano admin (painel). Devolve quem agiu."""
        if x_admin_key:
            if not hmac.compare_digest(x_admin_key, cfg.admin_api_key):
                raise ApiRuleError(401, "ADMIN_UNAUTHORIZED", "Chave administrativa inválida.")
            request.state.admin_actor = "admin_api"
            return "admin_api"
        user = auth_admin(request=request, authorization=authorization)
        actor = str(user.get("email") or user.get("id") or "admin")
        request.state.admin_actor = actor
        return actor

    # Medição de velocidade do painel no navegador (Admin > Velocidade).
    register_perf(app, store=store, auth_user=auth_any_no_terms, admin_dep=_admin_key_or_session)


    # ── Health & Feed Status ──────────────────────────────────────────────────

    @app.get("/health")
    def health():
        meta = store.get_json("snap:meta") or {}
        pushed_at = meta.get("pushed_at")
        age = round(time.time() - pushed_at, 2) if isinstance(pushed_at, (int, float)) else None
        return {
            "ok": True,
            "service": "magicwalls_cloud_saas",
            "db_backend": db.backend_name,
            "store_backend": store.backend_name,
            "feed_age_sec": age,
        }

    @app.get("/api/health")
    def public_health(response: Response):
        """Saúde completa (sem detalhes internos) do coletor; /health continua sendo só liveness."""
        response.headers["Cache-Control"] = "no-store"
        return _read_health_file("health.json", public=True)

    @app.get("/api/v1/admin/health", dependencies=[Depends(_require_admin)])
    def admin_health(response: Response):
        """Mesma saúde com `detail` por componente (nginx restringe a rota à Tailscale/loopback; exige X-Admin-Key)."""
        response.headers["Cache-Control"] = "no-store"
        return _read_health_file("health-admin.json", public=False)

    @app.get("/api/v1/feed/status")
    def feed_status():
        meta = store.get_json("snap:meta") or {}
        hb = db.get_latest_active_heartbeat() if not meta.get("producer_id") else None
        now = time.time()
        pushed_at = meta.get("pushed_at")
        age_sec = round(now - pushed_at, 2) if isinstance(pushed_at, (int, float)) else None
        if age_sec is None:
            status = "offline"
        elif age_sec > cfg.heartbeat_stale_sec:
            status = "stale"
        else:
            status = "live"
        return {
            "ok": True,
            "status": status,
            "active_producer_id": meta.get("producer_id") or (hb["producer_id"] if hb else None),
            "active_role": meta.get("producer_role") or (hb["role"] if hb else None),
            "age_sec": age_sec,
            "primary_failover_sec": cfg.primary_failover_sec,
            "server_time": int(now),
        }

    # ── Push Ingestion (Produtor Local / VPS -> Nuvem) ────────────────────────

    @app.post("/internal/v1/push/snapshot")
    async def push_snapshot(
        request: Request,
        x_mw_timestamp: str = Header(default="", alias="X-MW-Timestamp"),
        x_mw_producer_id: str = Header(default="", alias="X-MW-Producer-Id"),
        x_mw_producer_role: str = Header(default="primary", alias="X-MW-Producer-Role"),
        x_mw_signature: str = Header(default="", alias="X-MW-Signature"),
    ):
        raw_body = await request.body()
        ok_sig, reason = verify_push_signature(
            cfg.push_hmac_secret,
            x_mw_timestamp,
            x_mw_producer_id,
            x_mw_producer_role,
            raw_body,
            x_mw_signature,
        )
        if not ok_sig:
            raise ApiRuleError(401, "INVALID_PUSH_SIGNATURE", f"Falha HMAC do produtor: {reason}")

        content_enc = (request.headers.get("content-encoding") or "").lower()
        body_bytes = raw_body
        if "gzip" in content_enc or raw_body[:2] == b"\x1f\x8b":
            try:
                body_bytes = gzip.decompress(raw_body)
            except Exception:
                raise ApiRuleError(400, "INVALID_GZIP", "Corpo gzip inválido.")

        try:
            payload = json.loads(body_bytes.decode("utf-8"))
        except Exception:
            raise ApiRuleError(400, "INVALID_JSON", "JSON inválido no push.")

        producer_id = str(payload.get("producer_id") or x_mw_producer_id).strip()
        role = str(payload.get("producer_role") or x_mw_producer_role or "primary").strip().lower()
        if role not in ("primary", "standby"):
            role = "primary"

        # Failover Primary -> Hot Standby
        if role == "standby":
            primary_hb = db.get_primary_heartbeat()
            if primary_hb and (time.time() - float(primary_hb["last_seen_ts"])) < cfg.primary_failover_sec:
                _record_heartbeat(producer_id, "standby", len(raw_body), "standby_idle")
                return {
                    "ok": True,
                    "accepted": False,
                    "mode": "standby_idle",
                    "active_role": "primary",
                }

        _record_heartbeat(producer_id, role, len(raw_body), "active")

        if payload.get("heartbeat_only"):
            existing_meta = store.get_json("snap:meta") or {}
            existing_meta["producer_id"] = producer_id
            existing_meta["producer_role"] = role
            existing_meta["pushed_at"] = time.time()
            store.set_json("snap:meta", existing_meta, ttl_sec=cfg.snapshot_ttl_sec)
            return {
                "ok": True,
                "accepted": False,
                "mode": "heartbeat_only",
                "active_role": role,
                "needs_backfill": store.get_bytes("snap:has_backfill") is None,
            }

        snapshots = payload.get("snapshots") or {}
        ttl = cfg.snapshot_ttl_sec
        stored_keys = []
        for tier in ("core", "pro", "admin"):
            tier_map = snapshots.get(tier)
            if not isinstance(tier_map, dict):
                continue
            for ep_name, ep_val in tier_map.items():
                if ep_val is None:
                    continue
                is_day_snapshot = ep_name.startswith(("etapa1_day_", "m1_series_day_"))
                _store_snapshot_with_etag(tier, ep_name, ep_val, max(ttl, cfg.day_snapshot_ttl_sec) if is_day_snapshot else ttl)
                stored_keys.append(f"{tier}:{ep_name}")

        store.set_json(
            "snap:meta",
            {
                "producer_id": producer_id,
                "producer_role": role,
                "pushed_at": time.time(),
                "stored_keys": stored_keys,
            },
            ttl_sec=ttl,
        )
        return {
            "ok": True,
            "accepted": True,
            "mode": "active",
            "active_role": role,
            "stored_count": len(stored_keys),
            "needs_backfill": store.get_bytes("snap:has_backfill") is None,
        }

    # ── Auth & Anti-Rateio (Sessão Única + Detector de Abuso + Termos) ────────

    @app.post("/auth/login")
    def login(req: LoginRequest, request: Request):
        user = db.get_user_by_email(req.email)
        if not user or not verify_password(req.password, user["password_hash"]):
            raise ApiRuleError(401, "INVALID_CREDENTIALS", "E-mail ou senha inválidos.")

        # Trial vencido e plano suspenso entram com sessão restrita (só rotas de assinatura, ver auth_billing).
        # Conta bloqueada por abuso continua sem entrar.
        restricted = ""
        try:
            _check_subscription_access(user)
        except ApiRuleError as exc:
            if exc.code not in _RESTRICTED_LOGIN_CODES:
                raise
            restricted = exc.code

        sid = secrets.token_urlsafe(24)
        client_ip = _extract_client_ip(request)
        ua = request.headers.get("user-agent", "")
        prev_sess = store.get_json(f"sess:{user['id']}")
        abuse = db.record_login_and_check_abuse(
            user_id=user["id"],
            session_id=sid,
            ip=client_ip,
            device_fp=req.device_fp,
            user_agent=ua,
            max_switches=cfg.max_device_switches_per_day,
            exempt_from_block=(str(user.get("plan") or "").lower() == "admin" or bool(restricted)),
        )
        if abuse["blocked"]:
            store.delete(f"sess:{user['id']}")
            _invalidate_user_cache(user["id"])
            notify_admin_telegram(
                cfg.telegram_bot_token,
                cfg.telegram_chat_id,
                f"[ANTI-RATEIO BLOQUEIO] Conta {user['email']} bloqueada por {abuse['switches']} trocas de dispositivo/IP em {abuse['trading_day']}.",
            )
            raise ApiRuleError(
                403,
                "ACCOUNT_ABUSE_BLOCKED",
                "Conta bloqueada preventivamente por excesso de trocas de dispositivo/IP no mesmo pregão.",
            )

        is_admin_login = str(user.get("plan") or "").lower() == "admin"
        # Admin não derruba a própria outra sessão; os demais continuam com sessão única.
        if not is_admin_login and prev_sess and prev_sess.get("sid") and prev_sess.get("sid") != sid:
            db.log_audit(
                user_id=user["id"],
                event_type="SESSION_REPLACED",
                ip=client_ip,
                device_fp=req.device_fp,
                user_agent=ua,
                details={
                    "previous_session_id": prev_sess.get("sid"),
                    "new_session_id": sid,
                },
            )
        db.log_audit(
            user_id=user["id"],
            event_type="LOGIN_OK",
            ip=client_ip,
            device_fp=req.device_fp,
            user_agent=ua,
            details={"session_id": sid, "switches_today": abuse["switches"]},
        )

        new_sess = {
            "sid": sid,
            "ip": client_ip,
            "device_fp": req.device_fp,
            "created_at": int(time.time()),
        }
        if is_admin_login:
            new_sess["sids"] = ((_session_ids(prev_sess) if prev_sess else []) + [sid])[-_ADMIN_MAX_SESSIONS:]
        store.set_json(f"sess:{user['id']}", new_sess, ttl_sec=cfg.jwt_ttl_sec)

        token = create_access_token(
            jwt_secret=cfg.jwt_secret,
            user_id=user["id"],
            email=user["email"],
            plan=user["plan"],
            session_id=sid,
            ttl_sec=cfg.jwt_ttl_sec,
        )
        return {
            "ok": True,
            "access_token": token,
            "token_type": "bearer",
            "session_id": sid,
            "restricted": restricted,
            "user": _pub_user(user),
        }

    @app.post("/auth/accept-terms")
    def accept_terms(req: AcceptTermsRequest, request: Request, user: dict = Depends(auth_session_only)):
        version = (req.terms_version or cfg.terms_version).strip()
        if version != cfg.terms_version:
            raise ApiRuleError(400, "TERMS_VERSION_MISMATCH", f"Versão de termos exigida: {cfg.terms_version}")
        client_ip = _extract_client_ip(request)
        ua = request.headers.get("user-agent", "")
        updated = db.accept_terms(user["id"], version, client_ip, user_agent=ua)
        _invalidate_user_cache(user["id"])
        db.log_audit(
            user_id=user["id"],
            event_type="TERMS_ACCEPTED",
            ip=client_ip,
            user_agent=ua,
            details={"terms_version": version},
        )
        return {
            "ok": True,
            "user": _pub_user(updated),
        }

    @app.get("/auth/me")
    def auth_me(user: dict = Depends(auth_any_no_terms)):
        return {
            "ok": True,
            "user": _pub_user(user),
        }

    @app.post("/auth/logout")
    def logout(request: Request, user: dict = Depends(auth_session_only)):
        this_sid = getattr(request.state, "session_id", "")
        current = store.get_json(f"sess:{user['id']}")
        others = [s for s in _session_ids(current) if s != this_sid] if current else []
        if str(user.get("plan") or "").lower() == "admin" and others:
            # admin com outros navegadores logados: sai só este; os demais seguem
            store.set_json(f"sess:{user['id']}", {**current, "sid": others[-1], "sids": others}, ttl_sec=cfg.jwt_ttl_sec)
        else:
            store.delete(f"sess:{user['id']}")
            db.clear_active_session(user["id"], reason="USER_LOGOUT")
        db.log_audit(
            user_id=user["id"],
            event_type="LOGOUT",
            ip=_extract_client_ip(request),
            user_agent=request.headers.get("user-agent", ""),
            details={"session_id": getattr(request.state, "session_id", "")},
        )
        return {"ok": True}

    # ── Ambiente de Ativação de Trials (15 Dias) & Lista de Espera ───────────

    @app.get("/api/v1/public/trial-config")
    def public_trial_config():
        cached = store.get_json("public:trial_config")
        if isinstance(cached, dict) and cached.get("ok") is True:
            return cached
        active_trials = db.count_active_trials()
        max_active = int(cfg.trial_max_active)
        slots_remaining = max(0, max_active - active_trials) if max_active > 0 else None
        accepting_trials = (cfg.trial_mode != "paused") and (max_active <= 0 or active_trials < max_active)
        payload = {
            "ok": True,
            "mode": cfg.trial_mode,
            "trial_days": billing_settings.trial_days,
            "accepting_trials": accepting_trials,
            "max_active": max_active,
            "active_trials": active_trials,
            "slots_remaining": slots_remaining,
            "require_invite_code": cfg.trial_mode == "invite_only",
            "turnstile_site_key": cfg.turnstile_site_key,
            "terms_version": cfg.terms_version,
        }
        store.set_json("public:trial_config", payload, ttl_sec=15)
        return payload

    @app.post("/auth/trial/register")
    def register_trial(req: TrialRegisterRequest, request: Request):
        if cfg.trial_mode == "paused":
            raise ApiRuleError(
                403,
                "TRIAL_PAUSED",
                "Novas ativações de teste estão pausadas no momento. Entre na lista de espera.",
            )

        full_name = req.full_name.strip()
        if len(full_name) < 3:
            raise ApiRuleError(400, "INVALID_NAME", "Informe seu nome completo (mínimo 3 caracteres).")

        clean_email = req.email.strip().lower()
        if not is_valid_email(clean_email):
            raise ApiRuleError(400, "INVALID_EMAIL", "Informe um e-mail válido.")
        if is_disposable_email_domain(clean_email):
            raise ApiRuleError(
                400,
                "DISPOSABLE_EMAIL_NOT_ALLOWED",
                "Use um e-mail permanente; endereços temporários não são aceitos.",
            )

        norm_phone = normalize_br_phone(req.phone)
        if not norm_phone:
            raise ApiRuleError(
                400,
                "INVALID_PHONE",
                "Informe um WhatsApp brasileiro válido com DDD (ex.: (11) 99999-9999).",
            )

        if len(req.password or "") < 8:
            raise ApiRuleError(400, "WEAK_PASSWORD", "A senha deve ter pelo menos 8 caracteres.")

        req_terms = (req.terms_version or cfg.terms_version).strip()
        if not req.accept_terms or req_terms != cfg.terms_version:
            raise ApiRuleError(
                400,
                "TERMS_REQUIRED",
                "É obrigatório aceitar os Termos de Uso CVM/LGPD para ativar o teste.",
            )

        client_ip = _extract_client_ip(request)
        ok_ts, _ts_reason = verify_turnstile_token(
            cfg.turnstile_secret_key,
            req.turnstile_token,
            remote_ip=client_ip,
        )
        if not ok_ts:
            raise ApiRuleError(
                400,
                "TURNSTILE_FAILED",
                "Validação anti-robô falhou. Conclua a verificação e tente novamente.",
            )

        clean_invite = req.invite_code.strip().upper()
        invite_row: Optional[dict[str, Any]] = None
        effective_days = billing_settings.trial_days
        if clean_invite or cfg.trial_mode == "invite_only":
            if not clean_invite:
                raise ApiRuleError(400, "INVALID_INVITE_CODE", "Código de convite obrigatório no momento.")
            invite_row = db.get_invite(clean_invite)
            if not invite_row or not invite_row.get("is_active"):
                raise ApiRuleError(400, "INVALID_INVITE_CODE", "Código de convite inválido ou inativo.")
            inv_exp = _parse_iso_utc(invite_row.get("expires_at"))
            if inv_exp is not None and datetime.now(timezone.utc) > inv_exp:
                raise ApiRuleError(400, "INVALID_INVITE_CODE", "Código de convite expirado.")
            max_uses = invite_row.get("max_uses")
            if max_uses is not None and int(invite_row.get("used_count") or 0) >= int(max_uses):
                raise ApiRuleError(400, "INVALID_INVITE_CODE", "Este código de convite já atingiu o limite de usos.")
            effective_days = max(1, min(90, int(invite_row.get("trial_days") or billing_settings.trial_days)))

        if invite_row is None and cfg.trial_max_active > 0:
            active_trials = db.count_active_trials()
            if active_trials >= cfg.trial_max_active:
                raise ApiRuleError(
                    409,
                    "TRIAL_CAPACITY_REACHED",
                    f"Lote atual de {cfg.trial_max_active} vagas preenchido. Entre na lista de espera para a próxima abertura.",
                )

        recent = db.count_recent_trial_registrations(client_ip, req.device_fp)
        if (
            (cfg.trial_max_per_ip_24h > 0 and recent["ip_24h"] >= cfg.trial_max_per_ip_24h)
            or (cfg.trial_max_per_fp_30d > 0 and recent["fp_30d"] >= cfg.trial_max_per_fp_30d)
        ):
            raise ApiRuleError(
                429,
                "TRIAL_RATE_LIMITED",
                "Limite de ativações de teste atingido para esta rede ou dispositivo.",
            )

        canon_email = canonicalize_email(clean_email)
        existing_user = (
            db.get_user_by_email(clean_email)
            or db.get_user_by_email(canon_email)
            or db.get_user_by_canonical_email(canon_email)
            or db.get_user_by_phone(norm_phone)
        )
        if existing_user is not None:
            raise ApiRuleError(
                409,
                "TRIAL_ALREADY_USED",
                "Já existe uma conta cadastrada para este e-mail ou WhatsApp. Use a aba Entrar.",
            )

        ua = request.headers.get("user-agent", "")
        acq_source = (req.utm_source or req.ref or ("invite" if invite_row else "direct")).strip()[:120]
        acq_meta = {
            k: v
            for k, v in {
                "utm_source": req.utm_source.strip()[:120],
                "utm_medium": req.utm_medium.strip()[:120],
                "utm_campaign": req.utm_campaign.strip()[:120],
                "ref": req.ref.strip()[:120],
                "invite_code": clean_invite[:64],
            }.items()
            if v
        }
        gateway = "trial_invite" if invite_row else "trial_self_serve"

        user = db.create_trial_user(
            email=clean_email,
            email_canonical=canon_email,
            password=req.password,
            full_name=full_name,
            phone=norm_phone,
            trial_days=effective_days,
            terms_version=cfg.terms_version,
            ip=client_ip,
            user_agent=ua,
            acquisition_source=acq_source,
            acquisition_meta=acq_meta,
            gateway=gateway,
            external_sub_id=clean_invite,
        )
        if invite_row:
            db.increment_invite_usage(clean_invite)

        sid = secrets.token_urlsafe(24)
        db.set_active_session(user["id"], sid, client_ip, req.device_fp, user_agent=ua)
        store.set_json(
            f"sess:{user['id']}",
            {
                "sid": sid,
                "ip": client_ip,
                "device_fp": req.device_fp,
                "created_at": int(time.time()),
            },
            ttl_sec=cfg.jwt_ttl_sec,
        )
        _invalidate_user_cache(user["id"])
        _invalidate_trial_config_cache()
        db.log_audit(
            user_id=user["id"],
            event_type="TRIAL_ACTIVATED",
            ip=client_ip,
            device_fp=req.device_fp,
            user_agent=ua,
            details={
                "trial_days": effective_days,
                "invite_code": clean_invite,
                "source": acq_source,
                "phone": norm_phone,
            },
        )
        notify_admin_telegram(
            cfg.telegram_bot_token,
            cfg.telegram_chat_id,
            f"[NOVO TRIAL {effective_days}D] {full_name} · {clean_email} · {norm_phone} · origem: {acq_source}",
        )

        token = create_access_token(
            jwt_secret=cfg.jwt_secret,
            user_id=user["id"],
            email=user["email"],
            plan=user["plan"],
            session_id=sid,
            ttl_sec=cfg.jwt_ttl_sec,
        )
        return {
            "ok": True,
            "access_token": token,
            "token_type": "bearer",
            "session_id": sid,
            "user": _pub_user(user),
        }

    @app.post("/auth/signup")
    def signup_for_checkout(req: SignupRequest, request: Request):
        """Conta de quem clicou em Assinar. Nunca recusa por causa do teste grátis (pausado, só convite, vagas cheias):
        o cadastro não pode quebrar a compra. A conta nasce sem acesso (só as telas de assinatura) e o plano escolhido
        é só registrado. Sem Turnstile de propósito: uma conta sem plano não dá acesso a nada, e o limite por IP segura abuso."""
        client_ip = _extract_client_ip(request)
        if not _bump_ip_rate_limit("signup", client_ip, limit=15):
            raise ApiRuleError(429, "RATE_LIMITED", "Muitas tentativas. Tente de novo mais tarde.")

        full_name = req.full_name.strip()
        if len(full_name) < 3:
            raise ApiRuleError(400, "INVALID_NAME", "Informe seu nome completo (mínimo 3 caracteres).")
        clean_email = req.email.strip().lower()
        if not is_valid_email(clean_email):
            raise ApiRuleError(400, "INVALID_EMAIL", "Informe um e-mail válido.")
        if is_disposable_email_domain(clean_email):
            raise ApiRuleError(400, "DISPOSABLE_EMAIL_NOT_ALLOWED", "Use um e-mail permanente; endereços temporários não são aceitos.")
        norm_phone = normalize_br_phone(req.phone)
        if not norm_phone:
            raise ApiRuleError(400, "INVALID_PHONE", "Informe um WhatsApp brasileiro válido com DDD (ex.: (11) 99999-9999).")
        if len(req.password or "") < 8:
            raise ApiRuleError(400, "WEAK_PASSWORD", "A senha deve ter pelo menos 8 caracteres.")
        req_terms = (req.terms_version or cfg.terms_version).strip()
        if not req.accept_terms or req_terms != cfg.terms_version:
            raise ApiRuleError(400, "TERMS_REQUIRED", "É obrigatório aceitar os Termos de Uso para criar a conta.")

        canon_email = canonicalize_email(clean_email)
        email_user = (
            db.get_user_by_email(clean_email)
            or db.get_user_by_email(canon_email)
            or db.get_user_by_canonical_email(canon_email)
        )
        if email_user is not None:
            raise ApiRuleError(409, "ACCOUNT_EXISTS", "Já existe uma conta com este e-mail. Use a aba Entrar.")
        if db.get_user_by_phone(norm_phone) is not None:
            # Só o WhatsApp repete: o e-mail é novo, então não adianta mandar a pessoa entrar.
            raise ApiRuleError(409, "PHONE_IN_USE", "Este WhatsApp já está vinculado a outra conta. Use outro número ou entre com o e-mail dessa conta.")

        ua = request.headers.get("user-agent", "")
        plan_intent = (req.plan or "").strip().lower()
        plan_intent = plan_intent if plan_intent in PAID_PLANS else ""
        acq_source = (req.utm_source or req.ref or "checkout").strip()[:120]
        acq_meta = {
            k: v
            for k, v in {
                "utm_source": req.utm_source.strip()[:120],
                "utm_medium": req.utm_medium.strip()[:120],
                "utm_campaign": req.utm_campaign.strip()[:120],
                "ref": req.ref.strip()[:120],
                "plan_intent": plan_intent,
            }.items()
            if v
        }
        user = db.create_trial_user(
            email=clean_email,
            email_canonical=canon_email,
            password=req.password,
            full_name=full_name,
            phone=norm_phone,
            trial_days=cfg.signup_trial_days,
            terms_version=cfg.terms_version,
            ip=client_ip,
            user_agent=ua,
            acquisition_source=acq_source,
            acquisition_meta=acq_meta,
            gateway="signup_checkout",
            external_sub_id="",
        )

        sid = secrets.token_urlsafe(24)
        db.set_active_session(user["id"], sid, client_ip, req.device_fp, user_agent=ua)
        store.set_json(
            f"sess:{user['id']}",
            {"sid": sid, "ip": client_ip, "device_fp": req.device_fp, "created_at": int(time.time())},
            ttl_sec=cfg.jwt_ttl_sec,
        )
        _invalidate_user_cache(user["id"])
        _invalidate_trial_config_cache()
        db.log_audit(
            user_id=user["id"],
            event_type="SIGNUP_FOR_CHECKOUT",
            ip=client_ip,
            device_fp=req.device_fp,
            user_agent=ua,
            details={"plan_intent": plan_intent, "source": acq_source, "trial_days": cfg.signup_trial_days},
        )
        notify_admin_telegram(
            cfg.telegram_bot_token,
            cfg.telegram_chat_id,
            f"[NOVA CONTA PARA ASSINAR] {full_name} · {clean_email} · plano: {plan_intent or '-'} · origem: {acq_source}",
        )
        token = create_access_token(
            jwt_secret=cfg.jwt_secret,
            user_id=user["id"],
            email=user["email"],
            plan=user["plan"],
            session_id=sid,
            ttl_sec=cfg.jwt_ttl_sec,
        )
        return {
            "ok": True,
            "access_token": token,
            "token_type": "bearer",
            "session_id": sid,
            "user": _pub_user(user),
            # sem acesso aos gráficos até pagar: o front abre só as telas de assinatura
            **({"restricted": "TRIAL_EXPIRED"} if cfg.signup_trial_days <= 0 else {}),
        }

    @app.post("/api/v1/public/waitlist")
    def join_waitlist(req: WaitlistRequest, request: Request):
        clean_email = req.email.strip().lower()
        if not is_valid_email(clean_email):
            raise ApiRuleError(400, "INVALID_EMAIL", "Informe um e-mail válido.")
        if is_disposable_email_domain(clean_email):
            raise ApiRuleError(400, "DISPOSABLE_EMAIL_NOT_ALLOWED", "Use um e-mail permanente.")
        norm_phone = normalize_br_phone(req.phone)
        if not norm_phone:
            raise ApiRuleError(400, "INVALID_PHONE", "Informe um WhatsApp brasileiro válido com DDD.")
        full_name = req.full_name.strip()
        if len(full_name) < 2:
            raise ApiRuleError(400, "INVALID_NAME", "Informe seu nome.")

        client_ip = _extract_client_ip(request)
        ok_ts, _ts_reason = verify_turnstile_token(
            cfg.turnstile_secret_key,
            req.turnstile_token,
            remote_ip=client_ip,
        )
        if not ok_ts:
            raise ApiRuleError(400, "TURNSTILE_FAILED", "Validação anti-robô falhou.")

        if not _bump_ip_rate_limit("wl_rl", client_ip, limit=5, window_sec=3600):
            raise ApiRuleError(429, "WAITLIST_RATE_LIMITED", "Muitas solicitações. Tente novamente mais tarde.")

        acq_source = (req.utm_source or req.ref or req.source or "waitlist").strip()[:120]
        meta = {
            k: v
            for k, v in {
                "utm_source": req.utm_source.strip()[:120],
                "utm_medium": req.utm_medium.strip()[:120],
                "utm_campaign": req.utm_campaign.strip()[:120],
                "ref": req.ref.strip()[:120],
                "ip": client_ip,
            }.items()
            if v
        }
        lead = db.upsert_waitlist_lead(
            email=clean_email,
            full_name=full_name,
            phone=norm_phone,
            source=acq_source,
            meta=meta,
        )
        db.log_audit(
            user_id=None,
            event_type="WAITLIST_JOINED",
            ip=client_ip,
            user_agent=request.headers.get("user-agent", ""),
            details={"email": clean_email, "phone": norm_phone, "source": acq_source},
        )
        notify_admin_telegram(
            cfg.telegram_bot_token,
            cfg.telegram_chat_id,
            f"[LISTA DE ESPERA] {full_name} · {clean_email} · {norm_phone}",
        )
        return {"ok": True, "lead": lead}

    @app.post("/auth/trial/conversion-intent")
    def trial_conversion_intent(
        req: ConversionIntentRequest,
        request: Request,
        authorization: str = Header(default=""),
    ):
        client_ip = _extract_client_ip(request)
        if not _bump_ip_rate_limit("ci_rl", client_ip, limit=10, window_sec=3600):
            raise ApiRuleError(429, "RATE_LIMITED", "Muitas solicitações. Tente novamente em instantes.")

        user: Optional[dict[str, Any]] = None
        if authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
            payload = decode_access_token(cfg.jwt_secret, token)
            if payload and payload.get("sub"):
                try:
                    user = db.get_user_by_id(int(payload["sub"]))
                except ValueError:
                    user = None

        if user is None and req.email.strip():
            clean_email = req.email.strip().lower()
            canon = canonicalize_email(clean_email)
            user = (
                db.get_user_by_email(clean_email)
                or db.get_user_by_canonical_email(canon)
            )

        if user is None:
            raise ApiRuleError(404, "USER_NOT_FOUND", "Conta de teste não localizada.")

        phone_val = normalize_br_phone(req.phone) or (user.get("phone") or "")
        note = req.note.strip()[:240]
        ua = request.headers.get("user-agent", "")
        db.log_audit(
            user_id=user["id"],
            event_type="TRIAL_CONVERSION_INTENT",
            ip=client_ip,
            user_agent=ua,
            details={"email": user["email"], "phone": phone_val, "note": note},
        )
        db.upsert_waitlist_lead(
            email=user["email"],
            full_name=user.get("full_name") or "",
            phone=phone_val,
            source="trial_conversion_intent",
            meta={"user_id": user["id"], "note": note, "plan": user.get("plan") or "trial"},
        )
        notify_admin_telegram(
            cfg.telegram_bot_token,
            cfg.telegram_chat_id,
            f"[INTERESSE PAGAMENTO] {user.get('full_name') or user['email']} · {phone_val}",
        )
        return {"ok": True, "message": "Interesse registrado. Nossa equipe avisará no WhatsApp/e-mail assim que a cobrança abrir."}

    # ── Rotas do Terminal Web (Servidas do Cache + Server-Side Entitlements) ──

    @app.get("/api/compass/etapa1")
    def get_etapa1(
        request: Request,
        lite: str = Query(default="0"),
        date_str: Optional[str] = Query(default=None),
        user: dict = Depends(auth_core),
    ):
        tier = "pro" if PLAN_RANK.get(user["plan"].lower(), 0) >= PLAN_RANK["pro"] else "core"
        clean_date = (date_str or "").strip()
        is_valid_date = (
            len(clean_date) == 10
            and clean_date[4] == "-"
            and clean_date[7] == "-"
            and clean_date[:4].isdigit()
            and clean_date[5:7].isdigit()
            and clean_date[8:].isdigit()
        )
        if is_valid_date:
            day_resp = _etag_response(
                request,
                f"snap:{tier}:etapa1_day_{clean_date}",
                f"etag:{tier}:etapa1_day_{clean_date}",
            )
            if day_resp is not None:
                return day_resp
        want_lite = lite in ("1", "true", "True")
        primary_ep = "etapa1_lite" if want_lite else "etapa1_full"
        fallback_ep = "etapa1_full" if want_lite else "etapa1_lite"
        primary_key = f"snap:{tier}:{primary_ep}"
        fallback_key = f"snap:{tier}:{fallback_ep}"
        primary_etag_key = f"etag:{tier}:{primary_ep}"
        fallback_etag_key = f"etag:{tier}:{fallback_ep}"
        if not is_valid_date:
            resp = _etag_response(request, primary_key, primary_etag_key) or _etag_response(
                request, fallback_key, fallback_etag_key
            )
            if resp is None:
                raise ApiRuleError(503, "FEED_UNAVAILABLE", "Dados ao vivo ainda não publicados pelo produtor.")
            return resp
        data = store.get_json(primary_key) or store.get_json(fallback_key)
        if data is None:
            raise ApiRuleError(503, "FEED_UNAVAILABLE", "Dados ao vivo ainda não publicados pelo produtor.")
        if is_valid_date:
            live_date = str(data.get("selected_date") or "").strip()
            if live_date != clean_date:
                # Nunca devolver barras de outro pregão quando o usuário pediu uma data histórica não armazenada
                avail = data.get("available_dates") or []
                empty_assets = {}
                for sym in ("WIN", "WDO"):
                    src_asset = data.get(sym) if isinstance(data.get(sym), dict) else {}
                    empty_assets[sym] = {
                        "asset": sym,
                        "active_contract": src_asset.get("active_contract") or sym,
                        "session_date": clean_date,
                        "last_price": 0,
                        "open_price": 0,
                        "vwap": 0,
                        "all_walls": [],
                        "walls_radar": {},
                        "session_totals": {},
                        "caminho_a": {
                            "ref_date": clean_date,
                            "m5_dealer_vs_flow_series": [],
                            "flow_windows": [],
                            "asg_hud": {},
                            "signals_log": [],
                        },
                    }
                return {
                    "ok": True,
                    "is_historical": True,
                    "selected_date": clean_date,
                    "available_dates": avail,
                    "WIN": empty_assets["WIN"],
                    "WDO": empty_assets["WDO"],
                }
        return (
            _etag_response(request, primary_key, primary_etag_key)
            or _etag_response(request, fallback_key, fallback_etag_key)
            or data
        )

    @app.get("/api/compass/dates")
    def get_compass_dates(user: dict = Depends(auth_core)):
        """Pregões guardados no servidor, do mais novo ao mais antigo. Não depende do snapshot ao vivo,
        então o usuário consulta dias anteriores mesmo quando o produtor está parado."""
        tier = "pro" if PLAN_RANK.get(user["plan"].lower(), 0) >= PLAN_RANK["pro"] else "core"
        cache_key = f"days_index:{tier}"
        dates = store.get_json(cache_key)
        if not isinstance(dates, list):
            today = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=-3))).date()
            dates = []
            for back in range(0, cfg.day_snapshot_ttl_sec // 86400 + 1):
                d = (today - timedelta(days=back)).isoformat()
                if store.get_bytes(f"snap:{tier}:etapa1_day_{d}") is not None:
                    dates.append(d)
            store.set_json(cache_key, dates, ttl_sec=30)
        live = store.get_bytes(f"snap:{tier}:etapa1_lite") is not None or store.get_bytes(f"snap:{tier}:etapa1_full") is not None
        return {"ok": True, "dates": dates, "live": live}

    @app.get("/api/compass/m1_series")
    def get_m1_series(
        request: Request,
        date_str: Optional[str] = Query(default=None),
        user: dict = Depends(auth_core),
    ):
        tier = "pro" if PLAN_RANK.get(user["plan"].lower(), 0) >= PLAN_RANK["pro"] else "core"
        clean_date = (date_str or "").strip()
        if (
            len(clean_date) == 10
            and clean_date[4] == "-"
            and clean_date[7] == "-"
            and clean_date[:4].isdigit()
            and clean_date[5:7].isdigit()
            and clean_date[8:].isdigit()
        ):
            day_resp = _etag_response(
                request,
                f"snap:{tier}:m1_series_day_{clean_date}",
                f"etag:{tier}:m1_series_day_{clean_date}",
            ) or _etag_response(
                request,
                f"snap:core:m1_series_day_{clean_date}",
                f"etag:core:m1_series_day_{clean_date}",
            )
            if day_resp is not None:
                return day_resp
        resp = _etag_response(request, f"snap:{tier}:m1_series", f"etag:{tier}:m1_series") or _etag_response(
            request, "snap:core:m1_series", "etag:core:m1_series"
        )
        if resp is None:
            raise ApiRuleError(503, "FEED_UNAVAILABLE", "Série M1 ainda não disponível.")
        return resp

    def _serve_pro_snapshot(snapshot_key: str):
        data = store.get_json(f"snap:pro:{snapshot_key}")
        if data is None:
            raise ApiRuleError(503, "FEED_UNAVAILABLE", f"Snapshot {snapshot_key} ainda não disponível.")
        return data

    @app.get("/api/v2/regime")
    def get_v2_regime(_user: dict = Depends(auth_pro)):
        return _serve_pro_snapshot("regime")

    @app.get("/api/performance")
    def get_performance(_user: dict = Depends(auth_pro)):
        return _serve_pro_snapshot("performance")

    @app.get("/api/di-regime")
    def get_di_regime(_user: dict = Depends(auth_pro)):
        return _serve_pro_snapshot("di_regime")

    @app.get("/api/history")
    def get_history(_user: dict = Depends(auth_pro)):
        return _serve_pro_snapshot("history")

    @app.get("/api/gex-walls")
    def get_gex_walls(_user: dict = Depends(auth_pro)):
        return _serve_pro_snapshot("gex_walls")

    # ---------- Radar de opções ----------
    # Calculado no ks4 por scripts/options_radar_worker.py (à parte do server.py, para não travar o gráfico ao vivo)
    # e enviado pelo publicador como snapshots "pro". Pedido de ativo/vencimento que ainda não foi calculado entra
    # numa fila; o publicador busca a fila (rota interna abaixo) e o worker calcula em segundos.
    RADAR_REQ_KEY = "options_radar:requests"
    RADAR_REQ_TTL_S = 120.0
    RADAR_STALE_S = 300.0

    def _radar_enqueue(item: dict) -> None:
        now = time.time()
        reqs = [r for r in (store.get_json(RADAR_REQ_KEY) or []) if now - float(r.get("ts", 0)) < RADAR_REQ_TTL_S]
        sig = json.dumps({k: v for k, v in item.items() if k != "ts"}, sort_keys=True)
        reqs = [r for r in reqs if json.dumps({k: v for k, v in r.items() if k != "ts"}, sort_keys=True) != sig]
        reqs.append(dict(item, ts=now))
        store.set_json(RADAR_REQ_KEY, reqs[-50:], ttl_sec=int(RADAR_REQ_TTL_S))

    def _radar_snapshot(name: str):
        return store.get_json(f"snap:pro:options_radar_{name}")

    def options_radar_analyze_key(symbol: str, expiry: str = "") -> str:
        """Igual a scripts/options_radar_worker.py (analyze_key)."""
        sym = "".join(c for c in str(symbol or "").upper() if c.isalnum())[:12]
        exp = str(expiry or "").strip()[:10] or "default"
        return f"analyze_{sym}_{exp}"

    @app.get("/api/options-strategy-radar/analyze")
    def get_options_radar_analyze(symbol: str = "PETR4", expiry: str = "", force: int = 0,
                                  _user: dict = Depends(auth_pro)):
        sym = "".join(c for c in str(symbol or "").upper() if c.isalnum())[:12] or "PETR4"
        exp = str(expiry or "").strip()[:10]
        data = _radar_snapshot(options_radar_analyze_key(sym, exp))
        age = time.time() - float((data or {}).get("radar_generated_at") or 0)
        if data is None or age > RADAR_STALE_S:
            _radar_enqueue({"kind": "analyze", "symbol": sym, "expiry": exp})
        if data is None:
            return {"ok": False, "pending": True, "symbol": sym,
                    "error": f"Calculando {sym}{' (vencimento ' + exp + ')' if exp else ''}. A tela atualiza sozinha em instantes."}
        return data

    @app.get("/api/options-strategy-radar/screener")
    def get_options_radar_screener(force: int = 0, _user: dict = Depends(auth_pro)):
        data = _radar_snapshot("screener")
        if data is None:
            return {"ok": False, "rows": [], "errors": ["Radar ainda não publicado pelo servidor."]}
        return data

    @app.get("/api/options-strategy-radar/win-context")
    def get_options_radar_win_context(force: int = 0, _user: dict = Depends(auth_pro)):
        return _radar_snapshot("win_context") or {"ok": False, "error": "Termômetro de opções ainda não publicado."}

    @app.get("/api/options-strategy-radar/equity-curves")
    def get_options_radar_equity_curves(_user: dict = Depends(auth_pro)):
        return _radar_snapshot("equity_curves") or {"ok": False, "error": "Curvas de capital ainda não publicadas."}

    @app.get("/api/options-strategy-radar/journal")
    def get_options_radar_journal(refresh: int = 1, _user: dict = Depends(auth_pro)):
        return _radar_snapshot("journal") or {"ok": False, "open": [], "closed": [], "summary": {},
                                              "error": "Diário ainda não publicado."}

    @app.get("/api/options-strategy-radar/quotes")
    def get_options_radar_quotes(tickers: str = "", _user: dict = Depends(auth_pro)):
        want = [t.strip().upper()[:20] for t in (tickers or "").split(",") if t.strip()][:24]
        snap = _radar_snapshot("quotes") or {}
        allq = snap.get("quotes") or {}
        quotes = {t: allq[t] for t in want if t in allq}
        missing = [t for t in want if t not in allq]
        if missing:
            _radar_enqueue({"kind": "quotes", "tickers": missing})
        return {"ok": True, "quotes": quotes, "timestamp": snap.get("timestamp") or ""}

    _RADAR_READ_ONLY = ("No site, o diário automático do radar é só leitura. "
                        "A sua simulação fica salva neste navegador.")

    @app.post("/api/options-strategy-radar/journal/register")
    def post_options_radar_register(_user: dict = Depends(auth_pro)):
        return JSONResponse(status_code=403, content={"ok": False, "error": _RADAR_READ_ONLY})

    @app.post("/api/options-strategy-radar/journal/close")
    def post_options_radar_close(_user: dict = Depends(auth_pro)):
        return JSONResponse(status_code=403, content={"ok": False, "error": _RADAR_READ_ONLY})

    @app.delete("/api/options-strategy-radar/journal/{pos_id}")
    def delete_options_radar_position(pos_id: str, _user: dict = Depends(auth_pro)):
        return JSONResponse(status_code=403, content={"ok": False, "error": _RADAR_READ_ONLY})

    @app.get("/internal/v1/options-radar/requests")
    def get_options_radar_requests(
        x_mw_timestamp: str = Header(default="", alias="X-MW-Timestamp"),
        x_mw_producer_id: str = Header(default="", alias="X-MW-Producer-Id"),
        x_mw_producer_role: str = Header(default="primary", alias="X-MW-Producer-Role"),
        x_mw_signature: str = Header(default="", alias="X-MW-Signature"),
    ):
        ok_sig, reason = verify_push_signature(cfg.push_hmac_secret, x_mw_timestamp, x_mw_producer_id,
                                               x_mw_producer_role, b"", x_mw_signature)
        if not ok_sig:
            raise ApiRuleError(401, "INVALID_PUSH_SIGNATURE", f"Falha HMAC do produtor: {reason}")
        now = time.time()
        reqs = [r for r in (store.get_json(RADAR_REQ_KEY) or []) if now - float(r.get("ts", 0)) < RADAR_REQ_TTL_S]
        return {"ok": True, "requests": reqs}

    @app.get("/api/morning-brief")
    def get_morning_brief(_user: dict = Depends(auth_admin)):
        data = store.get_json("snap:admin:morning_brief")
        if data is None:
            raise ApiRuleError(503, "FEED_UNAVAILABLE", "Morning brief ainda não publicado pelo produtor.")
        return data

    @app.get("/api/compass/operacoes/calendario")
    def get_operacoes_calendario(request: Request, user: dict = Depends(auth_core)):
        """Calendário das operações do motor único: o registro de cada pregão (Estratégia 1 e 2), montado pelo
        publicador a partir dos mesmos arquivos que o gráfico desenha (scripts/cloud_publisher.py)."""
        tier = "pro" if PLAN_RANK.get(user["plan"].lower(), 0) >= PLAN_RANK["pro"] else "core"
        resp = _etag_response(request, f"snap:{tier}:ops_calendar", f"etag:{tier}:ops_calendar")
        if resp is None:
            raise ApiRuleError(503, "FEED_UNAVAILABLE", "Calendário das operações ainda não publicado pelo produtor.")
        return resp

    @app.post("/api/compass/operacoes")
    async def post_operacoes(request: Request, _user: dict = Depends(auth_core)):
        """Operações do dia pelo motor único (core/div_ops_ledger.py), barra a barra, para datas sem registro gravado.

        O registro ao vivo vem no próprio snapshot (caminho_a.ops_ledger); esta rota só reconstrói com a mesma regra.
        """
        try:
            body = await request.json()
        except Exception:
            raise ApiRuleError(400, "INVALID_JSON", "Corpo JSON inválido.")
        try:
            from core.div_ops_ledger import replay_from_request
        except ImportError:
            raise ApiRuleError(503, "ENGINE_UNAVAILABLE", "Motor de operações indisponível.")
        try:
            # fora do event loop: o replay é CPU pura e prendia login, snapshots e o webhook da Asaas
            view = await asyncio.to_thread(replay_from_request, body)
        except ValueError as exc:
            raise ApiRuleError(400, "INVALID_ASSET", str(exc))
        return {"ok": True, "ledger": view}

    # ── Camada 4 Anti-Rateio: Verificação de Licença MT5 (Tier QUANT) ─────────

    @app.get("/api/v1/mt5/verify")
    def verify_mt5_license(
        account_login: int = Query(...),
        token: str = Query(default=""),
        symbol: str = Query(default=""),
    ):
        user = db.get_user_by_mt5_login_and_token(account_login, token)
        if not user:
            return {"authorized": False, "reason": "INVALID_TOKEN"}

        if (user.get("status") or "").lower() not in ("active", "past_due"):
            return {"authorized": False, "reason": "SUSPENDED"}

        plan = (user.get("plan") or "none").lower()
        if PLAN_RANK.get(plan, 0) < PLAN_RANK["quant"]:
            return {"authorized": False, "reason": "PLAN_NOT_QUANT"}

        bound_login = user.get("mt5_account_login")
        if bound_login is None or int(bound_login) != int(account_login):
            return {"authorized": False, "reason": "ACCOUNT_MISMATCH"}

        exp = _parse_iso_utc(user.get("expires_at"))
        if exp is not None and datetime.now(timezone.utc) > exp:
            return {"authorized": False, "reason": "EXPIRED"}

        valid_until = exp.strftime("%Y-%m-%d") if exp else (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%d")
        sig = sign_mt5_license(cfg.mt5_license_secret, int(account_login), valid_until, plan)
        return {
            "authorized": True,
            "account_login": int(account_login),
            "symbol": symbol,
            "plan": plan,
            "valid_until": valid_until,
            "sig": sig,
        }

    # ── Webhooks de Pagamento (Kiwify / Asaas / Pagar.me / Stripe) ───────────

    @app.post("/webhooks/billing")
    async def billing_webhook(
        request: Request,
        x_mw_webhook_signature: str = Header(default="", alias="X-MW-Webhook-Signature"),
    ):
        raw_body = await request.body()
        if not verify_webhook_signature(cfg.billing_webhook_secret, raw_body, x_mw_webhook_signature):
            raise ApiRuleError(401, "INVALID_WEBHOOK_SIGNATURE", "Assinatura de webhook inválida.")

        try:
            body = json.loads(raw_body.decode("utf-8"))
        except Exception:
            raise ApiRuleError(400, "INVALID_JSON", "Payload JSON inválido.")

        return _apply_billing_event(body)

    def _apply_billing_event(body: dict[str, Any]) -> dict[str, Any]:
        """Aplica um evento de cobrança já autenticado (formato interno, qualquer gateway)."""
        event = str(body.get("event") or "").strip().lower()
        email = str(body.get("email") or "").strip().lower()
        if not email:
            raise ApiRuleError(400, "EMAIL_REQUIRED", "E-mail obrigatório no webhook.")

        plan = str(body.get("plan") or "pro").strip().lower()
        if plan not in PLAN_RANK:
            plan = "pro"
        days = int(body.get("days") or 30)

        gateway = str(body.get("gateway") or "").strip()[:64]
        external_sub_id = str(body.get("external_sub_id") or body.get("subscription_id") or "").strip()[:128]

        if event in ("paid", "renewed", "subscription.active"):
            now_utc = datetime.now(timezone.utc)
            base = now_utc
            if body.get("extend_from_existing"):
                # Renovação paga antes do vencimento soma ao que sobra; trial e conta sem plano começam agora.
                prev = db.get_user_by_email(email)
                prev_exp = _parse_iso_utc(prev.get("expires_at")) if prev else None
                if (
                    prev
                    and str(prev.get("plan") or "").lower() in PAID_PLANS
                    and str(prev.get("status") or "").lower() == "active"
                    and prev_exp is not None
                    and prev_exp > now_utc
                ):
                    base = prev_exp
            expires_at = body.get("expires_at") or (base + timedelta(days=days)).replace(microsecond=0).isoformat()
            user = db.upsert_user(
                email=email,
                password=body.get("password"),
                full_name=str(body.get("full_name") or ""),
                cpf_masked=str(body.get("cpf_masked") or ""),
                plan=plan,
                status="active",
                expires_at=expires_at,
                mt5_account_login=body.get("mt5_account_login"),
                gateway=gateway,
                external_sub_id=external_sub_id,
            )
            _invalidate_user_cache(user["id"])
            _invalidate_trial_config_cache()
            db.log_audit(
                user_id=user["id"],
                event_type="BILLING_EVENT",
                details={"event": event, "action": "activated", "plan": user["plan"], "gateway": gateway, "external_sub_id": external_sub_id},
            )
            return {"ok": True, "action": "activated", "user_id": user["id"], "plan": user["plan"]}

        existing = db.get_user_by_email(email)
        if not existing:
            return {"ok": True, "action": "ignored_unknown_user"}

        if event in ("past_due", "payment_failed"):
            grace_exp = (datetime.now(timezone.utc) + timedelta(days=3)).replace(microsecond=0).isoformat()
            db.upsert_user(
                email=email,
                plan=existing["plan"],
                status="past_due",
                expires_at=grace_exp,
                gateway=gateway,
                external_sub_id=external_sub_id,
            )
            _invalidate_user_cache(existing["id"])
            db.log_audit(
                user_id=existing["id"],
                event_type="BILLING_EVENT",
                details={"event": event, "action": "grace_3d", "gateway": gateway, "external_sub_id": external_sub_id},
            )
            return {"ok": True, "action": "grace_3d", "user_id": existing["id"]}

        if event in ("canceled", "refunded", "chargeback", "subscription.canceled"):
            db.update_user_status(existing["id"], "suspended")
            store.delete(f"sess:{existing['id']}")
            _invalidate_user_cache(existing["id"])
            _invalidate_trial_config_cache()
            db.clear_active_session(existing["id"], reason=f"BILLING_{event.upper()}")
            db.log_audit(
                user_id=existing["id"],
                event_type="BILLING_EVENT",
                details={"event": event, "action": "suspended_and_revoked", "gateway": gateway, "external_sub_id": external_sub_id},
            )
            return {"ok": True, "action": "suspended_and_revoked", "user_id": existing["id"]}

        return {"ok": True, "action": "ignored_event", "event": event}

    # ── Webhook da Asaas ─────────────────────────────────────────────────────
    # A Asaas pausa a fila de webhooks depois de 15 respostas não-2xx seguidas e descarta eventos após 14 dias.
    # Por isso, depois de autenticado, este endpoint responde sempre 200; falhas ficam em billing_events.

    billing_settings = BillingSettings(db, cfg)
    app.state.billing_settings = billing_settings
    plan_catalog = LiveCatalog(billing_settings)   # acompanha o painel: preço novo vale sem reiniciar

    def _alert_admin(msg: str) -> None:
        try:
            notify_admin_telegram(cfg.telegram_bot_token, cfg.telegram_chat_id, msg)
        except Exception:
            pass  # alerta é só aviso: nunca derruba o processamento

    def _cancel_at_asaas(sub_id: str, why: str, user_id: int) -> None:
        """Melhor esforço: cancela uma assinatura na Asaas e registra o resultado. Nunca levanta."""
        if not sub_id or not billing_settings.api_key:
            return
        client = app.state.asaas_factory()
        try:
            client.cancel_subscription(sub_id)
            outcome = "cancelled"
        except AsaasNotFoundError:
            outcome = "not_found"
        except Exception as exc:
            outcome = f"failed:{type(exc).__name__}"
            _alert_admin(f"[PAGAMENTO] Não consegui cancelar a assinatura {sub_id} na Asaas ({why}, usuário {user_id}). Cancele à mão.")
        finally:
            client.close()
        db.log_audit(
            user_id=user_id,
            event_type="BILLING_SUBSCRIPTION_CANCELLED",
            details={"provider_id": sub_id, "why": why, "outcome": outcome},
        )

    def _handle_asaas_event(ev) -> tuple[str, str]:
        """Devolve (status, detalhe) do tratamento: processed | skipped."""
        if ev.action == "ignored":
            return "skipped", f"evento sem efeito: {ev.event_type}"
        ref = parse_external_reference(ev.external_reference)
        if not ref and ev.checkout_session:
            # Cartão: o checkout hospedado não passa o externalReference para a assinatura nem para a cobrança.
            # O vínculo vem do id do checkout que registramos ao iniciá-lo.
            attempt = db.find_checkout_attempt(ev.checkout_session)
            if attempt and attempt.get("user_id") and (attempt.get("details") or {}).get("plan"):
                ref = (int(attempt["user_id"]), str(attempt["details"]["plan"]).lower())
        if not ref:
            return "skipped", "sem externalReference mw:<usuario>:<plano>"
        user_id, plan = ref
        if plan not in PAID_PLANS:
            return "skipped", f"plano desconhecido: {plan}"
        user = db.get_user_by_id(user_id)
        if not user:
            return "skipped", f"usuário {user_id} não encontrado"
        user_plan = str(user.get("plan") or "none").lower()
        status = str(user.get("status") or "").lower()
        if status == "blocked":
            # Bloqueio por abuso só o admin desfaz: cobrança nenhuma mexe nele.
            return "skipped", "conta bloqueada por abuso"
        current_sub = str(user.get("external_sub_id") or "") if user.get("gateway") == "asaas" else ""
        other_sub = bool(current_sub and ev.subscription_id and ev.subscription_id != current_sub)
        if ev.action == "canceled":
            # Cancelar a assinatura só impede a próxima cobrança: o acesso pago vai até expires_at.
            return "skipped", "cancelamento vale no fim do ciclo"

        upgrade_from = ""
        if ev.action != "paid":
            if user_plan not in PAID_PLANS:
                # Atraso ou reembolso de uma cobrança que nunca virou assinatura não mexe no trial nem na conta.
                return "skipped", f"usuário no plano {user_plan} não é assinante"
            if status not in ("active", "past_due"):
                return "skipped", f"usuário {status or 'sem status'}: o evento não altera"
            if other_sub:
                return "skipped", "evento de outra assinatura, não a atual"
        else:
            if status == "suspended" and user_plan in PAID_PLANS:
                last = db.get_last_audit_event(user["id"], "BILLING_EVENT")
                billing_suspended = bool(last and (last.get("details") or {}).get("action") == "suspended_and_revoked")
                if not billing_suspended:
                    _alert_admin(f"[PAGAMENTO] Pagamento de {user['email']} chegou, mas a conta está suspensa pelo admin. Nada foi alterado.")
                    return "skipped", "conta suspensa pelo admin"
                if current_sub and ev.subscription_id == current_sub:
                    return "skipped", "pagamento tardio da assinatura já suspensa"
            elif other_sub and status == "active" and user_plan in PAID_PLANS:
                exp = _parse_iso_utc(user.get("expires_at"))
                if exp is not None and exp > datetime.now(timezone.utc):
                    if PLAN_RANK.get(plan, 0) > PLAN_RANK.get(user_plan, 0):
                        upgrade_from = current_sub  # upgrade: a assinatura anterior sai depois de aplicar este pagamento
                    else:
                        _alert_admin(
                            f"[PAGAMENTO] Pagamento duplicado de {user['email']}: assinatura {ev.subscription_id} "
                            f"além da atual {current_sub}. Nada foi alterado; confira e estorne na Asaas."
                        )
                        return "skipped", "pagamento de segunda assinatura do mesmo plano"

        result = _apply_billing_event(
            {
                "event": ev.action,
                "email": user["email"],
                "plan": plan,
                "days": plan_catalog[plan].days if plan in plan_catalog else 30,
                "gateway": "asaas",
                "external_sub_id": ev.subscription_id,
                "extend_from_existing": True,
            }
        )
        if upgrade_from:
            _cancel_at_asaas(upgrade_from, "upgrade", user["id"])
        elif ev.action in ("refunded", "chargeback"):
            _cancel_at_asaas(current_sub or ev.subscription_id, ev.action, user["id"])
        return "processed", str(result.get("action") or "")

    transmissions = TransmissionRecorder(db)
    app.state.transmissions = transmissions

    def _record_outbound(method, path, status, ms, req_body, resp_body, error):
        ok = 200 <= int(status or 0) < 300
        transmissions.record(
            "out", method, "/v3/" + str(path).lstrip("/"), status, "ok" if ok else "error",
            duration_ms=ms, detail=error or ("" if ok else f"HTTP {status}"),
            request_body=req_body, response_body=resp_body,
            steps=[{"step": "Chamada à Asaas", "ok": ok, "note": f"{method} /v3/{str(path).lstrip('/')} → {status or 'sem resposta'}"}],
        )

    app.state.asaas_factory = lambda: AsaasClient(billing_settings.api_key, on_call=_record_outbound)

    @app.post("/api/v1/billing/checkout")
    def billing_checkout(body: CheckoutRequest, request: Request, user: dict = Depends(auth_billing)):
        ip = _extract_client_ip(request)
        if not _bump_ip_rate_limit("billing_checkout", ip, limit=20) or not _bump_ip_rate_limit(
            "billing_checkout_user", str(user["id"]), limit=10
        ):
            raise ApiRuleError(429, "RATE_LIMITED", "Muitas tentativas. Tente de novo mais tarde.")
        if not billing_settings.api_key:
            raise ApiRuleError(503, "BILLING_NOT_CONFIGURED", "Pagamento ainda não está configurado.")

        plan_key = (body.plan or "").strip().lower()
        plan = plan_catalog.get(plan_key)
        if plan is None:
            raise ApiRuleError(422, "INVALID_PLAN", "Plano inválido.")
        # Quem já tem este plano (ou um maior) ativo não paga de novo: a renovação é automática na Asaas.
        cur_plan = str(user.get("plan") or "none").lower()
        cur_exp = _parse_iso_utc(user.get("expires_at"))
        if (
            cur_plan in PAID_PLANS
            and str(user.get("status") or "").lower() == "active"
            and PLAN_RANK.get(cur_plan, 0) >= PLAN_RANK.get(plan_key, 99)
            and cur_exp is not None
            and cur_exp > datetime.now(timezone.utc)
        ):
            raise ApiRuleError(409, "ALREADY_SUBSCRIBED", "Você já tem uma assinatura ativa deste plano ou de um plano maior.")

        previous = db.get_last_audit_event(user["id"], "BILLING_CHECKOUT_STARTED")
        client = app.state.asaas_factory()
        try:
            result = start_checkout(
                client, user, plan, (body.method or "").strip().lower(), body.cpf_cnpj,
                billing_settings.app_base_url, datetime.fromisoformat(brt_today_str()).date(),
            )
            # Nova tentativa substitui a anterior que ficou sem pagar (Pix e boleto criam assinatura já no clique).
            prev_d = (previous or {}).get("details") or {}
            prev_id = str(prev_d.get("provider_id") or "")
            if prev_id and prev_id != result.get("provider_id") and prev_id != str(user.get("external_sub_id") or ""):
                cancel_pending_attempt(client, str(prev_d.get("method") or ""), prev_id)
        except CheckoutError as exc:
            raise ApiRuleError(exc.status, exc.code, exc.detail)
        finally:
            client.close()
        db.log_audit(
            user_id=user["id"],
            event_type="BILLING_CHECKOUT_STARTED",
            ip=ip,
            details={"plan": plan_key, "method": result["method"], "provider_id": result.get("provider_id", "")},
        )
        return {"ok": True, **{k: v for k, v in result.items() if k != "provider_id"}, "plan": plan_key}

    def _restriction_of(user: dict[str, Any]) -> str:
        try:
            _check_subscription_access(user)
        except ApiRuleError as exc:
            return exc.code
        return ""

    def _cancel_requested(user: dict[str, Any]) -> Optional[str]:
        """Data do pedido de cancelamento, se ele ainda vale (nenhum evento de cobrança veio depois)."""
        cancel = db.get_last_audit_event(user["id"], "BILLING_CANCEL_REQUESTED")
        if not cancel:
            return None
        last_billing = db.get_last_audit_event(user["id"], "BILLING_EVENT")
        c_ts = _parse_iso_utc(cancel.get("created_at"))
        b_ts = _parse_iso_utc(last_billing.get("created_at")) if last_billing else None
        if c_ts is not None and (b_ts is None or c_ts > b_ts):
            return cancel.get("created_at")
        return None

    _public_plans_cache: dict[str, Any] = {"at": 0.0, "data": None}

    @app.get("/api/v1/public/plans")
    def public_plans():
        """Página pública de planos: sem login. Preço vem do mesmo catálogo que cobra; só números dos fundadores."""
        now = time.monotonic()
        cached = _public_plans_cache["data"]
        if cached is not None and now - _public_plans_cache["at"] < 20:
            return cached
        try:
            founders = founders_summary(db.list_billing_customers())
        except Exception:
            founders = {"limit": FOUNDERS_LIMIT, "taken": 0, "remaining": FOUNDERS_LIMIT, "open": True, "unavailable": True}
        data = {
            "ok": True,
            "founders": founders,
            "plans": [
                {
                    "key": p.key, "name": p.name, "cycle": p.cycle, "price_cents": p.price_cents if p.sellable else None,
                    "available": p.sellable, "tagline": p.tagline, "features": list(p.features),
                    "access": [label for k, label in ACCESS_FEATURES if k in p.access],   # nomes dos recursos marcados em Admin > Planos
                    "highlight": p.highlight, "promo_label": p.promo_label,
                }
                for p in plan_catalog.values()
            ],
        }
        _public_plans_cache.update(at=now, data=data)
        return data

    @app.get("/api/v1/billing/plans")
    def billing_plans(user: dict = Depends(auth_billing)):
        return {
            "ok": True,
            "current_plan": str(user.get("plan") or "none").lower(),
            "methods": list(CHECKOUT_METHODS),
            "plans": [
                {
                    "key": p.key,
                    "name": p.name,
                    "cycle": p.cycle,
                    "price_cents": p.price_cents,
                    "value": p.value,
                    "available": p.sellable,
                }
                for p in plan_catalog.values()
            ],
        }

    @app.get("/api/v1/billing/status")
    def billing_status(user: dict = Depends(auth_billing)):
        reason = _restriction_of(user)
        return {
            "ok": True,
            "plan": str(user.get("plan") or "none").lower(),
            "status": str(user.get("status") or "suspended").lower(),
            "expires_at": user.get("expires_at"),
            "active": not reason,
            "restricted_reason": reason,
        }

    @app.get("/api/v1/billing/subscription")
    def billing_subscription(user: dict = Depends(auth_billing)):
        reason = _restriction_of(user)
        plan = str(user.get("plan") or "none").lower()
        cancel_at = _cancel_requested(user)
        return {
            "ok": True,
            "subscription": {
                "plan": plan,
                "status": str(user.get("status") or "suspended").lower(),
                "expires_at": user.get("expires_at"),
                "days_left": compute_days_left(user.get("expires_at")),
                "active": not reason,
                "restricted_reason": reason,
                "gateway": user.get("gateway") or "",
                "cancelable": bool(
                    plan in PAID_PLANS
                    and user.get("gateway") == "asaas"
                    and user.get("external_sub_id")
                    and not cancel_at
                    and not reason
                ),
                "cancel_requested_at": cancel_at,
            },
        }

    @app.post("/api/v1/billing/cancel")
    def billing_cancel(request: Request, user: dict = Depends(auth_billing)):
        """Cancela a renovação na Asaas. O acesso já pago continua até expires_at."""
        plan = str(user.get("plan") or "none").lower()
        sub_id = str(user.get("external_sub_id") or "")
        if plan not in PAID_PLANS or user.get("gateway") != "asaas" or not sub_id:
            raise ApiRuleError(409, "NO_ACTIVE_SUBSCRIPTION", "Não há assinatura ativa para cancelar.")
        if _cancel_requested(user):
            return {"ok": True, "already": True, "access_until": user.get("expires_at")}
        if not billing_settings.api_key:
            raise ApiRuleError(503, "BILLING_NOT_CONFIGURED", "Pagamento ainda não está configurado.")
        client = app.state.asaas_factory()
        try:
            client.cancel_subscription(sub_id)
        except AsaasNotFoundError:
            pass  # já não existe na Asaas: o pedido do cliente está atendido
        except AsaasError:
            raise ApiRuleError(502, "BILLING_PROVIDER_ERROR", "Não foi possível falar com o provedor de pagamento agora.")
        finally:
            client.close()
        db.log_audit(
            user_id=user["id"],
            event_type="BILLING_CANCEL_REQUESTED",
            ip=_extract_client_ip(request),
            details={"plan": plan, "provider_id": sub_id},
        )
        return {"ok": True, "already": False, "access_until": user.get("expires_at")}

    @app.post("/webhooks/asaas")
    @app.post("/webhooks/asaas/", include_in_schema=False)  # a Asaas não segue redirecionamento 307 se a URL for cadastrada com barra final
    async def asaas_webhook(
        request: Request,
        asaas_access_token: str = Header(default="", alias="asaas-access-token"),
    ):
        """Recebe o aviso da Asaas e registra o pedido inteiro (aceito ou recusado) para a tela de Requisições."""
        started = time.monotonic()
        raw = await request.body()
        info: dict[str, Any] = {"outcome": "", "event_type": "", "event_id": "", "detail": "", "steps": []}
        result: dict[str, Any] = {}
        code = 200
        try:
            result = await _asaas_webhook_inner(raw, asaas_access_token, info)
            return result
        except ApiRuleError as exc:
            code = exc.status_code
            result = {"ok": False, "code": exc.code, "detail": exc.detail}
            info["outcome"] = "invalid_token" if exc.code == "INVALID_WEBHOOK_TOKEN" else "error"
            info["detail"] = exc.detail
            raise
        finally:
            token_state = (
                "ausente" if not asaas_access_token
                else ("válido" if info["outcome"] != "invalid_token" else "inválido")
            )
            transmissions.record(
                "in", "POST", request.url.path, code, info["outcome"] or "ok",
                event_type=info["event_type"], event_id=info["event_id"], ip=_extract_client_ip(request),
                duration_ms=int((time.monotonic() - started) * 1000), detail=info["detail"],
                request_headers=safe_headers(request.headers, token_state),
                request_body=raw, response_body=result, steps=info["steps"],
            )

    async def _asaas_webhook_inner(raw: bytes, asaas_access_token: str, info: dict[str, Any]):
        steps = info["steps"]
        expected = billing_settings.webhook_token
        if not expected:
            steps.append({"step": "Conferir o token", "ok": False, "note": "O servidor ainda não tem token de webhook configurado."})
            raise ApiRuleError(401, "INVALID_WEBHOOK_TOKEN", "Token de webhook inválido.")
        if not hmac.compare_digest(asaas_access_token.encode("utf-8"), expected.encode("utf-8")):
            steps.append({"step": "Conferir o token", "ok": False, "note": "O token enviado pela Asaas não é o que está salvo no painel." if asaas_access_token else "A Asaas não enviou token."})
            raise ApiRuleError(401, "INVALID_WEBHOOK_TOKEN", "Token de webhook inválido.")
        steps.append({"step": "Conferir o token", "ok": True, "note": "Token válido."})

        try:
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("payload não é objeto")
        except Exception:
            info["outcome"], info["detail"] = "invalid_json", "O corpo não é um JSON de objeto."
            steps.append({"step": "Ler o corpo", "ok": False, "note": info["detail"]})
            return {"ok": False, "action": "invalid_json"}
        steps.append({"step": "Ler o corpo", "ok": True, "note": "JSON válido."})

        ev = parse_asaas_event(payload)
        info["event_type"], info["event_id"] = ev.event_type, ev.dedupe_key
        steps.append({"step": "Identificar o evento", "ok": True, "note": f"{ev.event_type} ({ev.dedupe_key})"})
        try:
            is_new = db.claim_billing_event("asaas", ev.dedupe_key, ev.event_type, payload)
        except Exception as exc:  # banco fora do ar ou migração 003 sem aplicar
            _alert_admin(f"[PAGAMENTO] Webhook Asaas não pôde ser registrado ({type(exc).__name__}). Evento {ev.event_type} {ev.dedupe_key}.")
            info["outcome"], info["detail"] = "claim_failed", f"{type(exc).__name__}"
            steps.append({"step": "Registrar o evento", "ok": False, "note": f"Falhou ({type(exc).__name__}). A migration 003 foi aplicada?"})
            return {"ok": False, "action": "claim_failed"}
        if not is_new:
            info["outcome"] = "duplicate"
            steps.append({"step": "Registrar o evento", "ok": True, "note": "Já recebido antes: ignorado (a Asaas pode reenviar)."})
            return {"ok": True, "action": "duplicate"}
        steps.append({"step": "Registrar o evento", "ok": True, "note": "Evento novo."})
        try:
            status, detail = _handle_asaas_event(ev)
            db.finish_billing_event("asaas", ev.dedupe_key, status, detail)
            info["outcome"], info["detail"] = status, detail
            steps.append({"step": "Processar o evento", "ok": status != "failed", "note": f"{status}: {detail}" if detail else status})
            return {"ok": True, "action": status, "detail": detail}
        except Exception as exc:  # nunca devolver erro à Asaas: a fila dela pausaria
            _alert_admin(
                f"[PAGAMENTO] Falha ao processar evento Asaas {ev.event_type} ({ev.dedupe_key}): {type(exc).__name__}. "
                "Fica como 'failed' em billing_events; reenvie pelo painel da Asaas depois de corrigir."
            )
            try:
                db.finish_billing_event("asaas", ev.dedupe_key, "failed", f"{type(exc).__name__}: {exc}")
            except Exception:
                pass
            info["outcome"], info["detail"] = "failed", f"{type(exc).__name__}: {exc}"[:300]
            steps.append({"step": "Processar o evento", "ok": False, "note": info["detail"]})
            return {"ok": False, "action": "failed"}

    # ── Backoffice Admin ──────────────────────────────────────────────────────

    @app.get("/api/v1/admin/overview", dependencies=[Depends(_admin_key_or_session)])
    def admin_overview():
        ov = db.get_admin_overview()
        ov["ok"] = True
        ov["feed"] = feed_status()
        # Mesma classificação da tela de Pagamentos, para as duas telas nunca discordarem.
        pay = {int(c["user_id"]): c for c in _billing_customers()}
        for u in ov.get("users", []):
            c = pay.get(int(u["id"]))
            u["payment_category"] = c["category"] if c else "other"
            u["plan_change_block"] = c["plan_change_block"] if c else ""
        ov["assignable_plans"] = list(ASSIGNABLE_PLANS)
        return ov

    # ── Administração de pagamentos (tela /admin/payments) ──────────────────────

    def _billing_customers() -> list[dict]:
        return build_customer_rows(db.list_billing_customers(), plan_catalog)

    @app.get("/api/v1/admin/payments/summary", dependencies=[Depends(_admin_key_or_session)])
    def admin_payments_summary():
        out = summarize(_billing_customers(), db.list_billing_events(limit=1000))
        out["ok"] = True
        out["sandbox"] = is_sandbox_key(billing_settings.api_key) if billing_settings.api_key else None
        return out

    @app.get("/api/v1/admin/payments/customers", dependencies=[Depends(_admin_key_or_session)])
    def admin_payments_customers(category: str = "", q: str = "", limit: int = 100, offset: int = 0):
        rows = filter_customers(_billing_customers(), category, q)
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        return {"ok": True, "total": len(rows), "limit": limit, "offset": offset, "customers": rows[offset:offset + limit]}

    @app.get("/api/v1/admin/payments/customers/{user_id}/charges", dependencies=[Depends(_admin_key_or_session)])
    def admin_payments_charges(user_id: int):
        """Cobranças da assinatura do cliente na Asaas. O link da cobrança é o que se manda ao cliente."""
        user = db.get_user_by_id(user_id)
        if not user:
            raise ApiRuleError(404, "USER_NOT_FOUND", "Usuário não encontrado.")
        sub_id = str(user.get("external_sub_id") or "")
        if str(user.get("gateway") or "") != "asaas" or not sub_id:
            return {"ok": True, "charges": [], "reason": "no_subscription"}
        if not billing_settings.api_key:
            raise ApiRuleError(503, "ASAAS_NOT_CONFIGURED", "Asaas não configurada neste ambiente.")
        client = app.state.asaas_factory()
        try:
            payments = client.list_subscription_payments(sub_id)
        except AsaasError as exc:
            raise ApiRuleError(502, "ASAAS_ERROR", f"Falha ao consultar a Asaas: {exc}")
        finally:
            client.close()
        charges = sorted((map_charge(p) for p in payments), key=lambda c: str(c["due_date"] or ""), reverse=True)
        return {"ok": True, "charges": charges, "subscription_id": sub_id}

    @app.get("/api/v1/admin/payments/events", dependencies=[Depends(_admin_key_or_session)])
    def admin_payments_events(status: str = "", user_id: int = 0, limit: int = 100):
        """Avisos de pagamento (webhook) com o cliente identificado. `user_id` filtra os de um cliente só."""
        limit = max(1, min(int(limit), 500))
        customers = db.list_billing_customers()
        users = {int(c["user_id"]): c for c in customers}
        sub_to_user = {
            str(c["external_sub_id"]): int(c["user_id"])
            for c in customers
            if c.get("external_sub_id") and str(c.get("gateway") or "") == "asaas"
        }
        fetch = 1000 if user_id else limit
        rows = [attribute_event(e, sub_to_user, users) for e in db.list_billing_events(status.strip().lower(), fetch, with_payload=True)]
        if user_id:
            rows = [e for e in rows if e["user"] and e["user"]["id"] == int(user_id)]
        return {"ok": True, "events": rows[:limit]}

    # ── Pagamentos > Asaas: toda a configuração da Asaas é feita aqui ────────────

    _FIELD_ALIASES = {"plans": "plans_json"}

    def _asaas_settings_view() -> dict[str, Any]:
        out = billing_settings.view()
        out["ok"] = True
        out["audit"] = db.list_billing_settings_audit(30)
        return out

    @app.get("/api/v1/admin/billing/asaas", dependencies=[Depends(_admin_key_or_session)])
    def admin_asaas_get():
        return _asaas_settings_view()

    @app.put("/api/v1/admin/billing/asaas")
    def admin_asaas_put(body: AsaasSettingsBody, actor: str = Depends(_admin_key_or_session)):
        warnings: list[str] = []
        updates: dict[str, str] = {}
        for key in ("asaas_api_key", "asaas_webhook_token", "app_base_url"):
            raw = getattr(body, key)
            if raw is not None and raw.strip():
                updates[key] = raw
        if body.plans is not None:
            current = {
                p.key: {"name": p.name, "cycle": p.cycle, "price_cents": p.price_cents}
                for p in billing_settings.catalog().values()
                if p.sellable
            }
            for plan_key, spec in body.plans.items():
                k = str(plan_key).strip().lower()
                if not isinstance(spec, dict) or not spec.get("price_cents"):
                    current.pop(k, None)   # preço vazio tira o plano da venda
                else:
                    current[k] = {**current.get(k, {}), **spec}
            updates["plans_json"] = json.dumps(current)
        try:
            for key, raw in updates.items():
                billing_settings.validate(key, raw)
        except SettingsError as exc:
            raise ApiRuleError(422, "INVALID_SETTING", str(exc))
        new_key = updates.get("asaas_api_key", "").strip()
        if new_key:
            before = billing_settings.environment()
            after = "sandbox" if is_sandbox_key(new_key) else "production"
            if after == "production" and not body.confirm_production:
                raise ApiRuleError(
                    409, "CONFIRM_PRODUCTION",
                    "Esta é uma chave de PRODUÇÃO: as cobranças serão reais. Confirme para salvar.",
                )
            if before and before != after and any(r.get("external_sub_id") for r in db.list_billing_customers()):
                warnings.append(
                    "Há clientes com assinatura criada no ambiente anterior. Eles não existem neste novo ambiente da Asaas."
                )
        try:
            for key, raw in updates.items():
                billing_settings.save(key, raw, actor)
        except SettingsError as exc:
            raise ApiRuleError(422, "INVALID_SETTING", str(exc))
        out = _asaas_settings_view()
        out["warnings"] = warnings
        out["saved"] = sorted(updates)
        return out

    # ── Planos: catálogo (preço, textos da vitrine, destaque, promoção) ───────────

    def _plans_view() -> dict[str, Any]:
        try:
            founders = founders_summary(db.list_billing_customers())
        except Exception:
            founders = None
        return {
            "ok": True,
            "plans": [plan_view(p) for p in plan_catalog.values()],
            "access_options": [{"key": k, "label": l} for k, l in ACCESS_FEATURES],
            "founders": founders,
            "trial_days": billing_settings.trial_days,
            "audit": [r for r in db.list_billing_settings_audit(30) if r.get("key") in ("plans_json", "trial_days")],
        }

    @app.get("/api/v1/admin/billing/plans", dependencies=[Depends(_admin_key_or_session)])
    def admin_plans_get():
        return _plans_view()

    @app.put("/api/v1/admin/billing/plans/{key}")
    def admin_plans_put(key: str, body: PlanPatch, actor: str = Depends(_admin_key_or_session)):
        patch = body.model_dump(exclude_unset=True)
        if not patch:
            raise ApiRuleError(422, "NOTHING_TO_SAVE", "Nada para salvar.")
        try:
            billing_settings.update_plan(key, patch, actor)
        except SettingsError as exc:
            raise ApiRuleError(422, "INVALID_SETTING", str(exc))
        _public_plans_cache["data"] = None   # a vitrine pública enxerga a mudança na hora
        return _plans_view()

    @app.put("/api/v1/admin/billing/trial-days")
    def admin_trial_days_put(body: TrialDaysBody, actor: str = Depends(_admin_key_or_session)):
        try:
            billing_settings.save("trial_days", str(body.days), actor)
        except SettingsError as exc:
            raise ApiRuleError(422, "INVALID_SETTING", str(exc))
        return _plans_view()

    @app.delete("/api/v1/admin/billing/plans/{key}")
    def admin_plans_reset(key: str, actor: str = Depends(_admin_key_or_session)):
        try:
            billing_settings.reset_plan(key, actor)
        except SettingsError as exc:
            raise ApiRuleError(422, "INVALID_SETTING", str(exc))
        _public_plans_cache["data"] = None
        return _plans_view()

    @app.post("/api/v1/admin/billing/asaas/webhook-token")
    def admin_asaas_generate_token(actor: str = Depends(_admin_key_or_session)):
        token = secrets.token_urlsafe(32)
        billing_settings.save("asaas_webhook_token", token, actor)
        out = _asaas_settings_view()
        out["generated_token"] = token   # única vez em que o valor aparece: é preciso colar no painel da Asaas
        return out

    @app.delete("/api/v1/admin/billing/asaas/{field}")
    def admin_asaas_clear(field: str, actor: str = Depends(_admin_key_or_session)):
        key = _FIELD_ALIASES.get(field, field)
        if key not in ALL_KEYS:
            raise ApiRuleError(404, "UNKNOWN_FIELD", "Campo desconhecido.")
        billing_settings.clear(key, actor)
        return _asaas_settings_view()

    @app.get("/api/v1/admin/billing/asaas/requests", dependencies=[Depends(_admin_key_or_session)])
    def admin_asaas_requests(direction: str = "", errors: bool = False, limit: int = 100):
        rows = db.list_billing_transmissions(direction, bool(errors), max(1, min(int(limit), 500)))
        return {"ok": True, "requests": rows}

    @app.get("/api/v1/admin/billing/asaas/requests/{tid}", dependencies=[Depends(_admin_key_or_session)])
    def admin_asaas_request_detail(tid: int):
        row = db.get_billing_transmission(tid)
        if not row:
            raise ApiRuleError(404, "REQUEST_NOT_FOUND", "Requisição não encontrada.")
        return {"ok": True, "request": parse_row(row)}

    @app.post("/api/v1/admin/billing/asaas/test")
    def admin_asaas_test(actor: str = Depends(_admin_key_or_session)):
        if not billing_settings.api_key:
            raise ApiRuleError(409, "ASAAS_NOT_CONFIGURED", "Configure a chave da Asaas antes de testar.")
        client = app.state.asaas_factory()
        try:
            client.check_credentials()
        except AsaasAuthError:
            raise ApiRuleError(422, "ASAAS_KEY_REJECTED", "A Asaas recusou a chave. Confira se é a chave certa e se está ativa.")
        except AsaasError as exc:
            raise ApiRuleError(502, "ASAAS_UNAVAILABLE", f"Não foi possível falar com a Asaas: {exc}")
        finally:
            try:
                client.close()
            except Exception:
                pass
        db.add_billing_settings_audit("asaas_api_key", "testada", actor, billing_settings.environment() or "")
        return {"ok": True, "environment": billing_settings.environment()}

    @app.post("/api/v1/admin/users", dependencies=[Depends(_require_admin)])
    def admin_upsert_user(req: AdminUpsertUserRequest):
        expires_at = req.expires_at
        if not expires_at and req.days is not None:
            expires_at = (datetime.now(timezone.utc) + timedelta(days=int(req.days))).replace(microsecond=0).isoformat()
        user = db.upsert_user(
            email=req.email,
            password=req.password,
            full_name=req.full_name,
            cpf_masked=req.cpf_masked,
            plan=req.plan.lower(),
            status=req.status.lower(),
            expires_at=expires_at,
            mt5_account_login=req.mt5_account_login,
            mt5_license_token=req.mt5_license_token,
            terms_version=req.terms_version,
        )
        _invalidate_user_cache(user["id"])
        _invalidate_trial_config_cache()
        return {
            "ok": True,
            "user": _pub_user(user),
            "mt5_license_token": user.get("mt5_license_token") or "",
        }

    @app.post("/api/v1/admin/users/{user_id}/kick", dependencies=[Depends(_admin_key_or_session)])
    def admin_kick_user(user_id: int, request: Request):
        store.delete(f"sess:{int(user_id)}")
        _invalidate_user_cache(int(user_id))
        db.clear_active_session(int(user_id), reason="ADMIN_KICK")
        db.log_audit(user_id=int(user_id), event_type="ADMIN_KICK", details={"kicked_by": getattr(request.state, "admin_actor", "admin_api")})
        return {"ok": True, "kicked_user_id": int(user_id)}

    @app.post("/api/v1/admin/users/{user_id}/unblock", dependencies=[Depends(_admin_key_or_session)])
    def admin_unblock_user(user_id: int):
        updated = db.unblock_user(user_id)
        if not updated:
            raise ApiRuleError(404, "USER_NOT_FOUND", "Usuário não encontrado.")
        _invalidate_user_cache(int(user_id))
        _invalidate_trial_config_cache()
        return {"ok": True, "user": _pub_user(updated)}

    @app.get("/api/v1/admin/trials", dependencies=[Depends(_admin_key_or_session)])
    def admin_trials_report():
        report = db.get_admin_trials_report()
        report["ok"] = True
        return report

    @app.get("/api/v1/admin/invites", dependencies=[Depends(_admin_key_or_session)])
    def admin_list_invites():
        return {"ok": True, "invites": db.list_invites()}

    @app.post("/api/v1/admin/invites", dependencies=[Depends(_admin_key_or_session)])
    def admin_upsert_invite(req: AdminInviteRequest, request: Request):
        clean_code = req.code.strip().upper()
        if not clean_code or len(clean_code) < 2:
            raise ApiRuleError(400, "INVALID_INVITE_CODE", "Código de convite inválido.")
        days = max(1, min(90, int(req.trial_days)))
        inv = db.upsert_invite(
            code=clean_code,
            label=req.label,
            trial_days=days,
            max_uses=req.max_uses,
            expires_at=req.expires_at,
            is_active=req.is_active,
        )
        _invalidate_trial_config_cache()
        db.log_audit(
            user_id=None,
            event_type="ADMIN_INVITE_UPSERT",
            details={"code": clean_code, "trial_days": days, "max_uses": req.max_uses, "is_active": req.is_active, "by": getattr(request.state, "admin_actor", "admin_api")},
        )
        return {"ok": True, "invite": inv}

    @app.post("/api/v1/admin/users/{user_id}/plan", dependencies=[Depends(_admin_key_or_session)])
    def admin_change_plan(user_id: int, req: AdminChangePlanRequest, request: Request):
        """Muda à mão o plano de quem NÃO paga pela Asaas (trial, cortesia). Quem tem assinatura ativa é recusado."""
        plan = req.plan.strip().lower()
        if plan not in ASSIGNABLE_PLANS:
            raise ApiRuleError(400, "PLAN_NOT_ALLOWED", f"Plano inválido. Use: {', '.join(ASSIGNABLE_PLANS)}.")
        days = max(1, min(365, int(req.days)))
        user = db.get_user_by_id(int(user_id))
        if not user:
            raise ApiRuleError(404, "USER_NOT_FOUND", "Usuário não encontrado.")
        row = next((c for c in db.list_billing_customers() if int(c["user_id"]) == int(user_id)), None)
        category = build_customer_rows([row], plan_catalog)[0]["category"] if row else "other"
        block = plan_change_block(category)
        if block == "ASAAS_ACTIVE":
            raise ApiRuleError(409, "PLAN_MANAGED_BY_ASAAS", "Este cliente paga pela Asaas: a mudança de plano é feita pelo checkout, não aqui.")
        if block == "ADMIN_PLAN":
            raise ApiRuleError(409, "ADMIN_PLAN_PROTECTED", "O plano de administrador não é alterado por esta tela.")
        if block == "BLOCKED":
            raise ApiRuleError(409, "USER_BLOCKED", "Conta bloqueada: desbloqueie antes de mudar o plano.")
        previous = {"plan": user.get("plan"), "status": user.get("status"), "expires_at": user.get("expires_at"), "gateway": user.get("gateway")}
        expires_at = (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0).isoformat()
        updated = db.upsert_user(
            email=user["email"], plan=plan, status="active", expires_at=expires_at,
            gateway=MANUAL_GATEWAY if plan != "trial" else str(user.get("gateway") or "trial_admin"),
        )
        _invalidate_user_cache(int(user_id))
        _invalidate_trial_config_cache()
        db.log_audit(
            user_id=int(user_id),
            event_type="ADMIN_CHANGE_PLAN",
            details={
                "from": previous, "to": {"plan": plan, "expires_at": expires_at, "days": days},
                "reason": req.reason.strip()[:300], "by": getattr(request.state, "admin_actor", "admin_api"),
            },
        )
        return {"ok": True, "user": _pub_user(updated)}

    @app.post("/api/v1/admin/users/{user_id}/extend", dependencies=[Depends(_admin_key_or_session)])
    def admin_extend_user(user_id: int, req: AdminExtendTrialRequest, request: Request):
        extra_days = max(1, min(365, int(req.days)))
        updated = db.extend_user_subscription(user_id, extra_days)
        if not updated:
            raise ApiRuleError(404, "USER_NOT_FOUND", "Usuário não encontrado.")
        _invalidate_user_cache(int(user_id))
        _invalidate_trial_config_cache()
        db.log_audit(
            user_id=int(user_id),
            event_type="ADMIN_EXTEND_TRIAL",
            details={"extra_days": extra_days, "expires_at": updated.get("expires_at"), "by": getattr(request.state, "admin_actor", "admin_api")},
        )
        return {"ok": True, "user": _pub_user(updated)}

    app.state.marketing_store = register_marketing(app, cfg, auth_admin, settings=billing_settings)
    register_captions(app, auth_admin, db)

    return app


app = create_app()
