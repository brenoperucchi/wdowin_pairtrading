# -*- coding: utf-8 -*-
"""
Camada de persistência dual do Cloud SaaS MagicWalls:
- SupabaseRestDatabase: PostgreSQL / PostgREST via httpx (/rest/v1/) usando as 5+1 tabelas oficiais
  (profiles, subscriptions, active_sessions, terms_acceptance, audit_logs, producer_heartbeats).
- SQLiteDatabase: fallback local com o mesmo schema 5+1 para desenvolvimento e testes offline.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import os
import secrets
import sqlite3
import threading
import time
from typing import Any, Optional, Sequence

import httpx

from cloud_saas.security import canonicalize_email, hash_password


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


BRT_TZ = timezone(timedelta(hours=-3))


def utc_today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def brt_today_str(now_utc: Optional[datetime] = None) -> str:
    ref = now_utc if now_utc is not None else datetime.now(timezone.utc)
    return ref.astimezone(BRT_TZ).strftime("%Y-%m-%d")


def _clean_ip(ip: str) -> str:
    return (ip or "unknown").strip()[:64]


def _clean_fp(device_fp: str) -> str:
    return (device_fp or "unknown").strip()[:128]


def _clean_ua(user_agent: str) -> str:
    return (user_agent or "").strip()[:240]


def _parse_iso_dt_utc(raw: Optional[str]) -> Optional[datetime]:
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


def _parse_json_obj(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def compute_days_left(expires_at: Optional[str], now_utc: Optional[datetime] = None) -> Optional[int]:
    exp = _parse_iso_dt_utc(expires_at)
    if exp is None:
        return None
    now = now_utc or datetime.now(timezone.utc)
    diff = (exp - now).total_seconds()
    if diff <= 0:
        return 0
    return int(math.ceil(diff / 86400.0))


def _compute_recent_trial_counts(
    rows: Sequence[dict[str, Any]],
    ip: str,
    device_fp: str,
    now_utc: Optional[datetime] = None,
) -> dict[str, int]:
    now = now_utc or datetime.now(timezone.utc)
    cutoff_24h = now - timedelta(hours=24)
    cutoff_30d = now - timedelta(days=30)
    clean_ip = _clean_ip(ip)
    clean_fp = _clean_fp(device_fp)
    check_ip = clean_ip not in ("", "unknown")
    check_fp = clean_fp not in ("", "unknown", "browser-default", "mwfp_fallback")

    ip_24h = 0
    fp_30d = 0
    for row in rows:
        dt = _parse_iso_dt_utc(row.get("created_at"))
        if dt is None or dt < cutoff_30d:
            continue
        if check_ip and dt >= cutoff_24h and str(row.get("ip") or "") == clean_ip:
            ip_24h += 1
        if check_fp and str(row.get("device_fp") or "") == clean_fp:
            fp_30d += 1
    return {"ip_24h": ip_24h, "fp_30d": fp_30d}


def _build_trials_report_from_rows(
    profiles: Sequence[dict[str, Any]],
    subs: Sequence[dict[str, Any]],
    waitlist: Sequence[dict[str, Any]],
    invites: Sequence[dict[str, Any]],
    conversion_intents_count: int,
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    now = now_utc or datetime.now(timezone.utc)
    sub_by_uid = {int(s["user_id"]): s for s in subs if s.get("user_id") is not None}

    trials_out: list[dict[str, Any]] = []
    total_trials = 0
    active_trials = 0
    expiring_3d = 0
    expired_trials = 0
    converted_trials = 0
    never_logged_in = 0

    for p in profiles:
        uid = int(p["id"])
        s = sub_by_uid.get(uid) or {}
        plan = str(s.get("plan") or "none").lower()
        trial_started = p.get("trial_started_at")
        if plan != "trial" and not trial_started:
            continue

        total_trials += 1
        is_blocked = bool(p.get("is_blocked"))
        raw_status = str(s.get("status") or "suspended").lower()
        effective_status = "blocked" if is_blocked else raw_status
        expires_at = s.get("expires_at")
        exp_dt = _parse_iso_dt_utc(expires_at)
        days_left = compute_days_left(expires_at, now_utc=now)
        is_expired = exp_dt is not None and now > exp_dt
        converted = plan not in ("none", "trial")
        is_active_trial = (
            plan == "trial"
            and effective_status == "active"
            and not is_expired
        )

        if converted:
            converted_trials += 1
        elif is_active_trial:
            active_trials += 1
            if days_left is not None and days_left <= 3:
                expiring_3d += 1
        else:
            expired_trials += 1

        if not p.get("last_login_at"):
            never_logged_in += 1

        trials_out.append(
            {
                "id": uid,
                "email": p.get("email") or "",
                "full_name": p.get("full_name") or "",
                "phone": p.get("phone") or "",
                "plan": plan,
                "status": "expired" if (plan == "trial" and effective_status == "active" and is_expired) else effective_status,
                "is_active_trial": is_active_trial,
                "converted": converted,
                "expires_at": expires_at,
                "days_left": days_left,
                "trial_started_at": trial_started or p.get("created_at"),
                "last_login_at": p.get("last_login_at"),
                "acquisition_source": p.get("acquisition_source") or "",
                "acquisition_meta": _parse_json_obj(p.get("acquisition_meta")),
                "gateway": s.get("gateway") or "",
                "created_at": p.get("created_at"),
            }
        )

    trials_out.sort(key=lambda item: int(item["id"]), reverse=True)
    waitlist_out = [
        {
            "id": w.get("id"),
            "email": w.get("email") or "",
            "full_name": w.get("full_name") or "",
            "phone": w.get("phone") or "",
            "source": w.get("source") or "",
            "meta": _parse_json_obj(w.get("meta")),
            "created_at": w.get("created_at"),
        }
        for w in waitlist
    ]
    invites_out = [
        {
            "code": inv.get("code") or "",
            "label": inv.get("label") or "",
            "trial_days": int(inv.get("trial_days") or 15),
            "max_uses": int(inv["max_uses"]) if inv.get("max_uses") is not None else None,
            "used_count": int(inv.get("used_count") or 0),
            "expires_at": inv.get("expires_at"),
            "is_active": bool(inv.get("is_active", True)),
            "created_at": inv.get("created_at"),
        }
        for inv in invites
    ]

    return {
        "summary": {
            "total_trials": total_trials,
            "active_trials": active_trials,
            "expiring_3d": expiring_3d,
            "expired_trials": expired_trials,
            "converted_trials": converted_trials,
            "never_logged_in": never_logged_in,
            "waitlist_count": len(waitlist_out),
            "conversion_intents_count": int(conversion_intents_count),
        },
        "trials": trials_out,
        "waitlist": waitlist_out,
        "invites": invites_out,
    }


def _resolve_mt5_token(
    plan: str,
    existing_token: Optional[str],
    mt5_license_token: Optional[str],
) -> str:
    if mt5_license_token is not None:
        return mt5_license_token
    if existing_token:
        return existing_token
    if plan in ("quant", "admin"):
        return secrets.token_urlsafe(18)
    return ""


def _compute_switch_stats(rows: Sequence[dict[str, Any]], max_switches: int) -> dict[str, Any]:
    switches = 0
    distinct_ips: set[str] = set()
    distinct_fps: set[str] = set()
    prev_pair: Optional[tuple[str, str]] = None
    for r in rows:
        ip = str(r.get("ip") or "")
        fp = str(r.get("device_fp") or "")
        distinct_ips.add(ip)
        distinct_fps.add(fp)
        pair = (ip, fp)
        if prev_pair is not None and pair != prev_pair:
            switches += 1
        prev_pair = pair
    # Uso legítimo em 2 aparelhos (ex.: PC + celular) tolera mais alternâncias antes de bloquear
    effective_limit = (
        max(int(max_switches) * 2, 12)
        if len(distinct_fps) <= 2 and len(distinct_ips) <= 2
        else int(max_switches)
    )
    return {
        "switches": switches,
        "distinct_ips": len(distinct_ips),
        "distinct_fps": len(distinct_fps),
        "effective_limit": effective_limit,
        "blocked": switches > effective_limit,
    }


def _compose_user_dict(
    profile: Optional[dict[str, Any]],
    sub: Optional[dict[str, Any]],
    latest_term: Optional[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    if not profile:
        return None
    is_blocked = bool(profile.get("is_blocked"))
    sub_data = sub or {}
    term_data = latest_term or {}
    sub_status = str(sub_data.get("status") or "suspended")
    effective_status = "blocked" if is_blocked else sub_status
    return {
        "id": int(profile["id"]),
        "email": profile["email"],
        "password_hash": profile["password_hash"],
        "full_name": profile.get("full_name") or "",
        "cpf_masked": profile.get("cpf_masked") or "",
        "phone": profile.get("phone") or "",
        "email_canonical": profile.get("email_canonical") or "",
        "trial_started_at": profile.get("trial_started_at"),
        "acquisition_source": profile.get("acquisition_source") or "",
        "acquisition_meta": _parse_json_obj(profile.get("acquisition_meta")),
        "role": profile.get("role") or "member",
        "is_blocked": is_blocked,
        "blocked_reason": profile.get("blocked_reason") or "",
        "plan": sub_data.get("plan") or "none",
        "status": effective_status,
        "expires_at": sub_data.get("expires_at"),
        "gateway": sub_data.get("gateway") or "",
        "external_sub_id": sub_data.get("external_sub_id") or "",
        "terms_version": term_data.get("terms_version") or "",
        "terms_accepted_at": term_data.get("accepted_at"),
        "terms_ip": term_data.get("ip") or "",
        "mt5_account_login": sub_data.get("mt5_account_login"),
        "mt5_license_token": sub_data.get("mt5_license_token") or "",
        "created_at": profile.get("created_at"),
        "last_login_at": profile.get("last_login_at"),
    }


def _build_abuse_flag_entry(row: dict[str, Any], email: str) -> dict[str, Any]:
    raw_details = row.get("details")
    if isinstance(raw_details, str):
        try:
            details = json.loads(raw_details) if raw_details else {}
        except Exception:
            details = {}
    elif isinstance(raw_details, dict):
        details = raw_details
    else:
        details = {}

    return {
        "id": row.get("id"),
        "user_id": row.get("user_id"),
        "email": email,
        "trading_day": str(row.get("trading_day") or ""),
        "switch_count": int(details.get("switch_count") or 0),
        "distinct_ips": int(details.get("distinct_ips") or 0),
        "distinct_fps": int(details.get("distinct_fps") or 0),
        "action_taken": str(details.get("action_taken") or "blocked"),
        "resolved": bool(row.get("resolved")),
        "created_at": row.get("created_at"),
    }


class BaseDatabase:
    """Contrato comum para persistência SaaS (Supabase PostgREST ou SQLite local)."""

    backend_name = "base"

    def close(self) -> None:
        raise NotImplementedError

    def get_user_by_email(self, email: str) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def get_user_by_id(self, user_id: int) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def get_user_by_mt5_login_and_token(self, account_login: int, token: str) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def upsert_user(
        self,
        email: str,
        password: Optional[str] = None,
        full_name: str = "",
        cpf_masked: str = "",
        plan: str = "core",
        status: str = "active",
        expires_at: Optional[str] = None,
        mt5_account_login: Optional[int] = None,
        mt5_license_token: Optional[str] = None,
        terms_version: Optional[str] = None,
        gateway: str = "",
        external_sub_id: str = "",
    ) -> dict[str, Any]:
        raise NotImplementedError

    def update_user_status(self, user_id: int, status: str) -> None:
        raise NotImplementedError

    def accept_terms(self, user_id: int, terms_version: str, ip: str, user_agent: str = "") -> dict[str, Any]:
        raise NotImplementedError

    def record_login_and_check_abuse(
        self,
        user_id: int,
        session_id: str,
        ip: str,
        device_fp: str,
        user_agent: str,
        max_switches: int,
        trading_day: Optional[str] = None,
        exempt_from_block: bool = False,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def set_active_session(
        self,
        user_id: int,
        session_id: str,
        ip: str,
        device_fp: str,
        user_agent: str = "",
        trading_day: Optional[str] = None,
    ) -> None:
        raise NotImplementedError

    def clear_active_session(self, user_id: int, reason: str = "REVOKED") -> None:
        raise NotImplementedError

    def get_active_session(self, user_id: int) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def log_audit(
        self,
        user_id: Optional[int],
        event_type: str,
        ip: str = "",
        device_fp: str = "",
        user_agent: str = "",
        details: Optional[dict[str, Any]] = None,
        trading_day: Optional[str] = None,
        resolved: bool = False,
    ) -> None:
        raise NotImplementedError

    def unblock_user(self, user_id: int) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def update_producer_heartbeat(self, producer_id: str, role: str, payload_bytes: int, status: str) -> None:
        raise NotImplementedError

    def get_primary_heartbeat(self) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def get_latest_active_heartbeat(self) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def get_admin_overview(self) -> dict[str, Any]:
        raise NotImplementedError

    def get_user_by_canonical_email(self, email_canonical: str) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def get_user_by_phone(self, phone: str) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def count_active_trials(self) -> int:
        raise NotImplementedError

    def count_recent_trial_registrations(self, ip: str, device_fp: str) -> dict[str, int]:
        raise NotImplementedError

    def create_trial_user(
        self,
        email: str,
        email_canonical: str,
        password: str,
        full_name: str,
        phone: str,
        trial_days: int,
        terms_version: str,
        ip: str,
        user_agent: str = "",
        acquisition_source: str = "",
        acquisition_meta: Optional[dict[str, Any]] = None,
        gateway: str = "trial_self_serve",
        external_sub_id: str = "",
    ) -> dict[str, Any]:
        raise NotImplementedError

    def extend_user_subscription(self, user_id: int, extra_days: int) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def get_invite(self, code: str) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def increment_invite_usage(self, code: str) -> None:
        raise NotImplementedError

    def upsert_invite(
        self,
        code: str,
        label: str = "",
        trial_days: int = 15,
        max_uses: Optional[int] = None,
        expires_at: Optional[str] = None,
        is_active: bool = True,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def list_invites(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def upsert_waitlist_lead(
        self,
        email: str,
        full_name: str = "",
        phone: str = "",
        source: str = "",
        meta: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def list_waitlist_leads(self, limit: int = 200) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_admin_trials_report(self) -> dict[str, Any]:
        raise NotImplementedError

    def get_last_audit_event(self, user_id: int, event_type: str) -> Optional[dict[str, Any]]:
        """Último registro de auditoria deste tipo para o usuário (ou None)."""
        raise NotImplementedError

    def find_checkout_attempt(self, provider_id: str) -> Optional[dict[str, Any]]:
        """Tentativa de checkout (BILLING_CHECKOUT_STARTED) cujo `provider_id` é este, com `user_id` e `details`."""
        raise NotImplementedError

    def claim_billing_event(self, source: str, event_id: str, event_type: str, payload: dict[str, Any]) -> bool:
        """Registra um evento de cobrança. True se é novo (ou se a tentativa anterior falhou); False se já foi visto."""
        raise NotImplementedError

    def finish_billing_event(self, source: str, event_id: str, status: str, detail: str = "") -> None:
        raise NotImplementedError

    def list_billing_customers(self) -> list[dict[str, Any]]:
        """Perfil + assinatura de todos os usuários, para a tela administrativa de pagamentos."""
        raise NotImplementedError

    def list_billing_events(self, status: str = "", limit: int = 200, with_payload: bool = False) -> list[dict[str, Any]]:
        """Eventos de webhook de pagamento, do mais novo para o mais antigo. O payload só vem se pedido."""
        raise NotImplementedError

    def get_billing_settings(self) -> dict[str, dict[str, Any]]:
        """Configuração da Asaas feita pelo painel: {chave: {value, is_secret, updated_at, updated_by}}."""
        raise NotImplementedError

    def put_billing_setting(self, key: str, value: str, is_secret: bool, actor: str) -> None:
        raise NotImplementedError

    def delete_billing_setting(self, key: str) -> None:
        raise NotImplementedError

    def add_billing_settings_audit(self, key: str, action: str, actor: str, detail: str = "") -> None:
        raise NotImplementedError

    def list_billing_settings_audit(self, limit: int = 30) -> list[dict[str, Any]]:
        raise NotImplementedError

    def add_billing_transmission(self, row: dict[str, Any]) -> int:
        """Registra um pedido recebido no webhook da Asaas ou uma chamada nossa à Asaas. Devolve o id."""
        raise NotImplementedError

    def list_billing_transmissions(self, direction: str = "", only_errors: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        """Resumo (sem cabeçalhos nem corpos), do mais novo para o mais antigo."""
        raise NotImplementedError

    def get_billing_transmission(self, tid: int) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def prune_billing_transmissions(self, keep: int = 3000) -> None:
        raise NotImplementedError


class SQLiteDatabase(BaseDatabase):
    """Repositório SQLite local com schema espelho 5+1 do Supabase para dev/testes."""

    backend_name = "sqlite"

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    full_name TEXT NOT NULL DEFAULT '',
                    cpf_masked TEXT NOT NULL DEFAULT '',
                    phone TEXT NOT NULL DEFAULT '',
                    email_canonical TEXT NOT NULL DEFAULT '',
                    trial_started_at TEXT,
                    acquisition_source TEXT NOT NULL DEFAULT '',
                    acquisition_meta TEXT NOT NULL DEFAULT '{}',
                    role TEXT NOT NULL DEFAULT 'member',
                    is_blocked INTEGER NOT NULL DEFAULT 0,
                    blocked_reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    last_login_at TEXT
                );

                CREATE TABLE IF NOT EXISTS subscriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL UNIQUE,
                    plan TEXT NOT NULL DEFAULT 'none',
                    status TEXT NOT NULL DEFAULT 'active',
                    expires_at TEXT,
                    gateway TEXT NOT NULL DEFAULT '',
                    external_sub_id TEXT NOT NULL DEFAULT '',
                    mt5_account_login INTEGER,
                    mt5_license_token TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES profiles(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_subscriptions_mt5_token
                    ON subscriptions(mt5_license_token);

                CREATE TABLE IF NOT EXISTS active_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    session_id TEXT NOT NULL,
                    ip TEXT NOT NULL,
                    device_fp TEXT NOT NULL,
                    user_agent TEXT NOT NULL DEFAULT '',
                    trading_day TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    revoked_reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    revoked_at TEXT,
                    FOREIGN KEY (user_id) REFERENCES profiles(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_active_sessions_user_day
                    ON active_sessions(user_id, trading_day, id);

                CREATE INDEX IF NOT EXISTS idx_active_sessions_user_active
                    ON active_sessions(user_id, is_active);

                CREATE TABLE IF NOT EXISTS terms_acceptance (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    terms_version TEXT NOT NULL,
                    ip TEXT NOT NULL DEFAULT '',
                    user_agent TEXT NOT NULL DEFAULT '',
                    accepted_at TEXT NOT NULL,
                    UNIQUE (user_id, terms_version),
                    FOREIGN KEY (user_id) REFERENCES profiles(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    event_type TEXT NOT NULL,
                    ip TEXT NOT NULL DEFAULT '',
                    device_fp TEXT NOT NULL DEFAULT '',
                    user_agent TEXT NOT NULL DEFAULT '',
                    trading_day TEXT,
                    details TEXT NOT NULL DEFAULT '{}',
                    resolved INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES profiles(id) ON DELETE SET NULL
                );

                CREATE INDEX IF NOT EXISTS idx_audit_logs_type_resolved
                    ON audit_logs(event_type, resolved, id DESC);

                CREATE TABLE IF NOT EXISTS producer_heartbeats (
                    producer_id TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
                    last_seen_ts REAL NOT NULL,
                    payload_bytes INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'online'
                );

                CREATE TABLE IF NOT EXISTS trial_invites (
                    code TEXT PRIMARY KEY,
                    label TEXT NOT NULL DEFAULT '',
                    trial_days INTEGER NOT NULL DEFAULT 15,
                    max_uses INTEGER,
                    used_count INTEGER NOT NULL DEFAULT 0,
                    expires_at TEXT,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS waitlist_leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL DEFAULT '',
                    phone TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    meta TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS billing_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    event_type TEXT NOT NULL DEFAULT '',
                    payload TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'received',
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    processed_at TEXT,
                    UNIQUE (source, event_id)
                );

                CREATE TABLE IF NOT EXISTS billing_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL DEFAULT '',
                    is_secret INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS billing_transmissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    direction TEXT NOT NULL,
                    method TEXT NOT NULL DEFAULT '',
                    path TEXT NOT NULL DEFAULT '',
                    status_code INTEGER NOT NULL DEFAULT 0,
                    outcome TEXT NOT NULL DEFAULT '',
                    event_type TEXT NOT NULL DEFAULT '',
                    event_id TEXT NOT NULL DEFAULT '',
                    ip TEXT NOT NULL DEFAULT '',
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    detail TEXT NOT NULL DEFAULT '',
                    request_headers TEXT NOT NULL DEFAULT '{}',
                    request_body TEXT NOT NULL DEFAULT '',
                    response_body TEXT NOT NULL DEFAULT '',
                    steps TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS billing_settings_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT NOT NULL,
                    action TEXT NOT NULL,
                    actor TEXT NOT NULL DEFAULT '',
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            existing_cols = {
                str(r["name"]) for r in self._conn.execute("PRAGMA table_info(profiles)").fetchall()
            }
            alter_specs = [
                ("phone", "TEXT NOT NULL DEFAULT ''"),
                ("email_canonical", "TEXT NOT NULL DEFAULT ''"),
                ("trial_started_at", "TEXT"),
                ("acquisition_source", "TEXT NOT NULL DEFAULT ''"),
                ("acquisition_meta", "TEXT NOT NULL DEFAULT '{}'"),
            ]
            for col_name, col_def in alter_specs:
                if col_name not in existing_cols:
                    self._conn.execute(f"ALTER TABLE profiles ADD COLUMN {col_name} {col_def}")
            self._conn.execute(
                "UPDATE profiles SET email_canonical = lower(trim(email)) WHERE email_canonical = ''"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_profiles_email_canonical ON profiles(email_canonical)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_profiles_phone ON profiles(phone)"
            )
            self._conn.commit()

    @staticmethod
    def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        return dict(row) if row is not None else None

    def _hydrate_user(self, profile_row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        profile = self._row_to_dict(profile_row)
        if not profile:
            return None
        uid = int(profile["id"])
        sub_row = self._conn.execute("SELECT * FROM subscriptions WHERE user_id = ? LIMIT 1", (uid,)).fetchone()
        term_row = self._conn.execute(
            "SELECT * FROM terms_acceptance WHERE user_id = ? ORDER BY accepted_at DESC, id DESC LIMIT 1",
            (uid,),
        ).fetchone()
        return _compose_user_dict(profile, self._row_to_dict(sub_row), self._row_to_dict(term_row))

    def get_user_by_email(self, email: str) -> Optional[dict[str, Any]]:
        clean = (email or "").strip().lower()
        if not clean:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM profiles WHERE email = ? LIMIT 1", (clean,)).fetchone()
            return self._hydrate_user(row)

    def get_user_by_id(self, user_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM profiles WHERE id = ? LIMIT 1", (int(user_id),)).fetchone()
            return self._hydrate_user(row)

    def get_user_by_mt5_login_and_token(self, account_login: int, token: str) -> Optional[dict[str, Any]]:
        clean_tok = (token or "").strip()
        if not clean_tok:
            return None
        with self._lock:
            sub = self._conn.execute(
                "SELECT user_id FROM subscriptions WHERE mt5_license_token = ? LIMIT 1",
                (clean_tok,),
            ).fetchone()
            if not sub:
                return None
            return self.get_user_by_id(int(sub["user_id"]))

    def upsert_user(
        self,
        email: str,
        password: Optional[str] = None,
        full_name: str = "",
        cpf_masked: str = "",
        plan: str = "core",
        status: str = "active",
        expires_at: Optional[str] = None,
        mt5_account_login: Optional[int] = None,
        mt5_license_token: Optional[str] = None,
        terms_version: Optional[str] = None,
        gateway: str = "",
        external_sub_id: str = "",
    ) -> dict[str, Any]:
        clean_email = email.strip().lower()
        now = utc_now_iso()
        role = "admin" if plan == "admin" else "member"
        is_blocked = 1 if status == "blocked" else 0
        blocked_reason = "ADMIN_BLOCK" if is_blocked else ""

        with self._lock:
            existing = self.get_user_by_email(clean_email)
            if existing is None:
                pw = password or secrets.token_urlsafe(12)
                tok = _resolve_mt5_token(plan, None, mt5_license_token)
                cur = self._conn.execute(
                    """
                    INSERT INTO profiles (
                        email, email_canonical, password_hash, full_name, cpf_masked, role, is_blocked,
                        blocked_reason, created_at, last_login_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (clean_email, canonicalize_email(clean_email), hash_password(pw), full_name, cpf_masked, role, is_blocked, blocked_reason, now, None),
                )
                uid = int(cur.lastrowid)
                self._conn.execute(
                    """
                    INSERT INTO subscriptions (
                        user_id, plan, status, expires_at, gateway, external_sub_id,
                        mt5_account_login, mt5_license_token, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (uid, plan, status, expires_at, gateway, external_sub_id, mt5_account_login, tok, now),
                )
                if terms_version:
                    self._conn.execute(
                        """
                        INSERT INTO terms_acceptance (user_id, terms_version, ip, user_agent, accepted_at)
                        VALUES (?, ?, 'admin-seed', 'admin-seed', ?)
                        """,
                        (uid, terms_version, now),
                    )
                self._conn.commit()
                return self.get_user_by_id(uid)  # type: ignore[return-value]

            uid = int(existing["id"])
            new_pw_hash = hash_password(password) if password else existing["password_hash"]
            new_tok = _resolve_mt5_token(plan, existing.get("mt5_license_token"), mt5_license_token)
            self._conn.execute(
                """
                UPDATE profiles SET
                    password_hash = ?,
                    full_name = CASE WHEN ? != '' THEN ? ELSE full_name END,
                    cpf_masked = CASE WHEN ? != '' THEN ? ELSE cpf_masked END,
                    role = ?,
                    is_blocked = ?,
                    blocked_reason = CASE WHEN ? = 1 THEN blocked_reason ELSE '' END
                WHERE id = ?
                """,
                (new_pw_hash, full_name, full_name, cpf_masked, cpf_masked, role, is_blocked, is_blocked, uid),
            )
            self._conn.execute(
                """
                UPDATE subscriptions SET
                    plan = ?,
                    status = ?,
                    expires_at = ?,
                    gateway = CASE WHEN ? != '' THEN ? ELSE gateway END,
                    external_sub_id = CASE WHEN ? != '' THEN ? ELSE external_sub_id END,
                    mt5_account_login = CASE WHEN ? IS NOT NULL THEN ? ELSE mt5_account_login END,
                    mt5_license_token = ?,
                    updated_at = ?
                WHERE user_id = ?
                """,
                (
                    plan,
                    status,
                    expires_at,
                    gateway,
                    gateway,
                    external_sub_id,
                    external_sub_id,
                    mt5_account_login,
                    mt5_account_login,
                    new_tok,
                    now,
                    uid,
                ),
            )
            if terms_version:
                self._conn.execute(
                    """
                    INSERT INTO terms_acceptance (user_id, terms_version, ip, user_agent, accepted_at)
                    VALUES (?, ?, 'admin-seed', 'admin-seed', ?)
                    ON CONFLICT(user_id, terms_version) DO UPDATE SET accepted_at = excluded.accepted_at
                    """,
                    (uid, terms_version, now),
                )
            self._conn.commit()
            return self.get_user_by_id(uid)  # type: ignore[return-value]

    def update_user_status(self, user_id: int, status: str) -> None:
        now = utc_now_iso()
        is_blocked = 1 if status == "blocked" else 0
        with self._lock:
            self._conn.execute(
                "UPDATE profiles SET is_blocked = ? WHERE id = ?",
                (is_blocked, int(user_id)),
            )
            self._conn.execute(
                "UPDATE subscriptions SET status = ?, updated_at = ? WHERE user_id = ?",
                (status, now, int(user_id)),
            )
            self._conn.commit()

    def accept_terms(self, user_id: int, terms_version: str, ip: str, user_agent: str = "") -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO terms_acceptance (user_id, terms_version, ip, user_agent, accepted_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, terms_version) DO UPDATE SET
                    ip = excluded.ip,
                    user_agent = excluded.user_agent,
                    accepted_at = excluded.accepted_at
                """,
                (int(user_id), terms_version, (ip or "")[:64], _clean_ua(user_agent), now),
            )
            self._conn.commit()
            return self.get_user_by_id(user_id)  # type: ignore[return-value]

    def record_login_and_check_abuse(
        self,
        user_id: int,
        session_id: str,
        ip: str,
        device_fp: str,
        user_agent: str,
        max_switches: int,
        trading_day: Optional[str] = None,
        exempt_from_block: bool = False,
    ) -> dict[str, Any]:
        day = trading_day or brt_today_str()
        now = utc_now_iso()
        clean_ip = _clean_ip(ip)
        clean_fp = _clean_fp(device_fp)
        clean_ua = _clean_ua(user_agent)
        uid = int(user_id)

        with self._lock:
            self._conn.execute("UPDATE profiles SET last_login_at = ? WHERE id = ?", (now, uid))
            self._conn.execute(
                """
                UPDATE active_sessions SET is_active = 0, revoked_reason = 'SESSION_REPLACED', revoked_at = ?
                WHERE user_id = ? AND is_active = 1
                """,
                (now, uid),
            )
            self._conn.execute(
                """
                INSERT INTO active_sessions (
                    user_id, session_id, ip, device_fp, user_agent, trading_day, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (uid, session_id, clean_ip, clean_fp, clean_ua, day, now),
            )
            rows = self._conn.execute(
                "SELECT ip, device_fp FROM active_sessions WHERE user_id = ? AND trading_day = ? ORDER BY id ASC",
                (uid, day),
            ).fetchall()
            stats = _compute_switch_stats([dict(r) for r in rows], max_switches)
            if exempt_from_block:
                stats["blocked"] = False

            if stats["blocked"]:
                self._conn.execute(
                    "UPDATE profiles SET is_blocked = 1, blocked_reason = 'ABUSE_DEVICE_SWITCHES' WHERE id = ?",
                    (uid,),
                )
                self._conn.execute(
                    "UPDATE subscriptions SET status = 'blocked', updated_at = ? WHERE user_id = ?",
                    (now, uid),
                )
                self._conn.execute(
                    """
                    UPDATE active_sessions SET is_active = 0, revoked_reason = 'ABUSE_BLOCKED', revoked_at = ?
                    WHERE user_id = ? AND is_active = 1
                    """,
                    (now, uid),
                )
                details = json.dumps(
                    {
                        "switch_count": stats["switches"],
                        "distinct_ips": stats["distinct_ips"],
                        "distinct_fps": stats["distinct_fps"],
                        "action_taken": "blocked",
                    },
                    separators=(",", ":"),
                )
                self._conn.execute(
                    """
                    INSERT INTO audit_logs (
                        user_id, event_type, ip, device_fp, user_agent, trading_day, details, resolved, created_at
                    ) VALUES (?, 'ABUSE_BLOCKED', ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (uid, clean_ip, clean_fp, clean_ua, day, details, now),
                )

            self._conn.commit()
            return {"trading_day": day, **stats}

    def set_active_session(
        self,
        user_id: int,
        session_id: str,
        ip: str,
        device_fp: str,
        user_agent: str = "",
        trading_day: Optional[str] = None,
    ) -> None:
        uid = int(user_id)
        now = utc_now_iso()
        day = trading_day or brt_today_str()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM active_sessions WHERE user_id = ? AND session_id = ? LIMIT 1",
                (uid, session_id),
            ).fetchone()
            self._conn.execute(
                """
                UPDATE active_sessions SET is_active = 0, revoked_reason = 'SESSION_REPLACED', revoked_at = ?
                WHERE user_id = ? AND is_active = 1 AND session_id != ?
                """,
                (now, uid, session_id),
            )
            if existing:
                self._conn.execute(
                    "UPDATE active_sessions SET is_active = 1, revoked_reason = '', revoked_at = NULL WHERE id = ?",
                    (existing["id"],),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO active_sessions (
                        user_id, session_id, ip, device_fp, user_agent, trading_day, is_active, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (uid, session_id, _clean_ip(ip), _clean_fp(device_fp), _clean_ua(user_agent), day, now),
                )
            self._conn.commit()

    def clear_active_session(self, user_id: int, reason: str = "REVOKED") -> None:
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                UPDATE active_sessions SET is_active = 0, revoked_reason = ?, revoked_at = ?
                WHERE user_id = ? AND is_active = 1
                """,
                (reason[:64], now, int(user_id)),
            )
            self._conn.commit()

    def get_active_session(self, user_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT session_id, ip, device_fp, created_at
                FROM active_sessions
                WHERE user_id = ? AND is_active = 1
                ORDER BY id DESC LIMIT 1
                """,
                (int(user_id),),
            ).fetchone()
            return dict(row) if row else None

    def log_audit(
        self,
        user_id: Optional[int],
        event_type: str,
        ip: str = "",
        device_fp: str = "",
        user_agent: str = "",
        details: Optional[dict[str, Any]] = None,
        trading_day: Optional[str] = None,
        resolved: bool = False,
    ) -> None:
        now = utc_now_iso()
        payload = json.dumps(details or {}, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_logs (
                    user_id, event_type, ip, device_fp, user_agent, trading_day, details, resolved, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(user_id) if user_id is not None else None,
                    event_type,
                    (ip or "")[:64],
                    (device_fp or "")[:128],
                    _clean_ua(user_agent),
                    trading_day or brt_today_str(),
                    payload,
                    1 if resolved else 0,
                    now,
                ),
            )
            self._conn.commit()

    def unblock_user(self, user_id: int) -> Optional[dict[str, Any]]:
        uid = int(user_id)
        day = brt_today_str()
        now = utc_now_iso()
        with self._lock:
            existing = self.get_user_by_id(uid)
            if not existing:
                return None
            self._conn.execute(
                "UPDATE profiles SET is_blocked = 0, blocked_reason = '' WHERE id = ?",
                (uid,),
            )
            self._conn.execute(
                "UPDATE subscriptions SET status = 'active', updated_at = ? WHERE user_id = ?",
                (now, uid),
            )
            self._conn.execute(
                "UPDATE audit_logs SET resolved = 1 WHERE user_id = ? AND event_type = 'ABUSE_BLOCKED' AND resolved = 0",
                (uid,),
            )
            self._conn.execute(
                "DELETE FROM active_sessions WHERE user_id = ? AND trading_day = ?",
                (uid, day),
            )
            self._conn.execute(
                """
                INSERT INTO audit_logs (user_id, event_type, trading_day, details, resolved, created_at)
                VALUES (?, 'ADMIN_UNBLOCK', ?, '{"action":"unblocked"}', 1, ?)
                """,
                (uid, day, now),
            )
            self._conn.commit()
            return self.get_user_by_id(uid)

    def update_producer_heartbeat(self, producer_id: str, role: str, payload_bytes: int, status: str) -> None:
        now_ts = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO producer_heartbeats (producer_id, role, last_seen_ts, payload_bytes, status)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(producer_id) DO UPDATE SET
                    role = excluded.role,
                    last_seen_ts = excluded.last_seen_ts,
                    payload_bytes = excluded.payload_bytes,
                    status = excluded.status
                """,
                (producer_id, role, now_ts, int(payload_bytes), status),
            )
            self._conn.commit()

    def get_primary_heartbeat(self) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM producer_heartbeats WHERE role = 'primary' ORDER BY last_seen_ts DESC LIMIT 1"
            ).fetchone()
            return self._row_to_dict(row)

    def get_latest_active_heartbeat(self) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM producer_heartbeats WHERE status = 'active' ORDER BY last_seen_ts DESC LIMIT 1"
            ).fetchone()
            if row is not None:
                return self._row_to_dict(row)
            row = self._conn.execute(
                "SELECT * FROM producer_heartbeats ORDER BY last_seen_ts DESC LIMIT 1"
            ).fetchone()
            return self._row_to_dict(row)

    def get_admin_overview(self) -> dict[str, Any]:
        with self._lock:
            plan_rows = self._conn.execute(
                """
                SELECT s.plan,
                       CASE WHEN p.is_blocked = 1 THEN 'blocked' ELSE s.status END AS status,
                       COUNT(*) AS cnt
                FROM subscriptions s
                JOIN profiles p ON p.id = s.user_id
                GROUP BY s.plan, CASE WHEN p.is_blocked = 1 THEN 'blocked' ELSE s.status END
                """
            ).fetchall()
            users_rows = self._conn.execute(
                """
                SELECT p.id, p.email, p.full_name, s.plan,
                       CASE WHEN p.is_blocked = 1 THEN 'blocked' ELSE s.status END AS status,
                       s.expires_at,
                       COALESCE((
                           SELECT t.terms_version FROM terms_acceptance t
                           WHERE t.user_id = p.id ORDER BY t.accepted_at DESC, t.id DESC LIMIT 1
                       ), '') AS terms_version,
                       s.mt5_account_login,
                       p.last_login_at
                FROM profiles p
                LEFT JOIN subscriptions s ON s.user_id = p.id
                ORDER BY p.id DESC LIMIT 100
                """
            ).fetchall()
            flags_rows = self._conn.execute(
                """
                SELECT a.*, p.email
                FROM audit_logs a
                LEFT JOIN profiles p ON p.id = a.user_id
                WHERE a.event_type = 'ABUSE_BLOCKED' AND a.resolved = 0
                ORDER BY a.id DESC LIMIT 50
                """
            ).fetchall()
            hb_rows = self._conn.execute(
                "SELECT * FROM producer_heartbeats ORDER BY last_seen_ts DESC"
            ).fetchall()

            return {
                "summary": [dict(r) for r in plan_rows],
                "users": [dict(r) for r in users_rows],
                "open_abuse_flags": [
                    _build_abuse_flag_entry(dict(r), str(r["email"] or "")) for r in flags_rows
                ],
                "producers": [dict(r) for r in hb_rows],
            }

    def get_user_by_canonical_email(self, email_canonical: str) -> Optional[dict[str, Any]]:
        clean = (email_canonical or "").strip().lower()
        if not clean:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM profiles WHERE email_canonical = ? LIMIT 1",
                (clean,),
            ).fetchone()
            if row is not None:
                return self._hydrate_user(row)
            all_rows = self._conn.execute("SELECT * FROM profiles").fetchall()
            for r in all_rows:
                if canonicalize_email(str(r["email"] or "")) == clean:
                    return self._hydrate_user(r)
            return None

    def get_user_by_phone(self, phone: str) -> Optional[dict[str, Any]]:
        clean = (phone or "").strip()
        if not clean:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM profiles WHERE phone = ? LIMIT 1",
                (clean,),
            ).fetchone()
            return self._hydrate_user(row)

    def count_active_trials(self) -> int:
        now = datetime.now(timezone.utc)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT s.expires_at
                FROM subscriptions s
                JOIN profiles p ON p.id = s.user_id
                WHERE s.plan = 'trial' AND s.status = 'active' AND p.is_blocked = 0
                """
            ).fetchall()
            active = 0
            for r in rows:
                exp = _parse_iso_dt_utc(r["expires_at"])
                if exp is None or exp > now:
                    active += 1
            return active

    def count_recent_trial_registrations(self, ip: str, device_fp: str) -> dict[str, int]:
        cutoff_30d = (datetime.now(timezone.utc) - timedelta(days=30)).replace(microsecond=0).isoformat()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT ip, device_fp, created_at
                FROM audit_logs
                WHERE event_type = 'TRIAL_ACTIVATED' AND created_at >= ?
                """,
                (cutoff_30d,),
            ).fetchall()
            return _compute_recent_trial_counts([dict(r) for r in rows], ip, device_fp)

    def create_trial_user(
        self,
        email: str,
        email_canonical: str,
        password: str,
        full_name: str,
        phone: str,
        trial_days: int,
        terms_version: str,
        ip: str,
        user_agent: str = "",
        acquisition_source: str = "",
        acquisition_meta: Optional[dict[str, Any]] = None,
        gateway: str = "trial_self_serve",
        external_sub_id: str = "",
    ) -> dict[str, Any]:
        clean_email = email.strip().lower()
        clean_canon = (email_canonical or canonicalize_email(clean_email)).strip().lower()
        now_dt = datetime.now(timezone.utc).replace(microsecond=0)
        now = now_dt.isoformat()
        expires_at = ((now_dt + timedelta(days=int(trial_days))) if int(trial_days) > 0 else (now_dt - timedelta(seconds=1))).isoformat()  # 0 dia: nasce sem acesso (só assinar)
        meta_json = json.dumps(acquisition_meta or {}, ensure_ascii=False, separators=(",", ":"))
        clean_ip = _clean_ip(ip)
        clean_ua = _clean_ua(user_agent)

        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO profiles (
                    email, password_hash, full_name, cpf_masked, phone, email_canonical,
                    trial_started_at, acquisition_source, acquisition_meta,
                    role, is_blocked, blocked_reason, created_at, last_login_at
                ) VALUES (?, ?, ?, '', ?, ?, ?, ?, ?, 'member', 0, '', ?, ?)
                """,
                (
                    clean_email,
                    hash_password(password),
                    full_name.strip()[:160],
                    phone.strip()[:32],
                    clean_canon,
                    now,
                    acquisition_source.strip()[:120],
                    meta_json,
                    now,
                    now,
                ),
            )
            uid = int(cur.lastrowid)
            self._conn.execute(
                """
                INSERT INTO subscriptions (
                    user_id, plan, status, expires_at, gateway, external_sub_id,
                    mt5_account_login, mt5_license_token, updated_at
                ) VALUES (?, 'trial', 'active', ?, ?, ?, NULL, '', ?)
                """,
                (uid, expires_at, gateway[:64], external_sub_id[:128], now),
            )
            if terms_version:
                self._conn.execute(
                    """
                    INSERT INTO terms_acceptance (user_id, terms_version, ip, user_agent, accepted_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, terms_version) DO UPDATE SET
                        ip = excluded.ip,
                        user_agent = excluded.user_agent,
                        accepted_at = excluded.accepted_at
                    """,
                    (uid, terms_version, clean_ip, clean_ua, now),
                )
            self._conn.commit()
            return self.get_user_by_id(uid)  # type: ignore[return-value]

    def extend_user_subscription(self, user_id: int, extra_days: int) -> Optional[dict[str, Any]]:
        uid = int(user_id)
        with self._lock:
            existing = self.get_user_by_id(uid)
            if not existing:
                return None
            now_dt = datetime.now(timezone.utc).replace(microsecond=0)
            curr_exp = _parse_iso_dt_utc(existing.get("expires_at"))
            base_dt = curr_exp if (curr_exp is not None and curr_exp > now_dt) else now_dt
            new_exp = (base_dt + timedelta(days=max(1, int(extra_days)))).isoformat()
            new_status = existing["status"] if existing.get("is_blocked") else "active"
            self._conn.execute(
                "UPDATE subscriptions SET expires_at = ?, status = ?, updated_at = ? WHERE user_id = ?",
                (new_exp, new_status, now_dt.isoformat(), uid),
            )
            self._conn.commit()
            return self.get_user_by_id(uid)

    def get_invite(self, code: str) -> Optional[dict[str, Any]]:
        clean = (code or "").strip().upper()
        if not clean:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM trial_invites WHERE code = ? LIMIT 1", (clean,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["is_active"] = bool(d.get("is_active"))
            return d

    def increment_invite_usage(self, code: str) -> None:
        clean = (code or "").strip().upper()
        if not clean:
            return
        with self._lock:
            self._conn.execute(
                "UPDATE trial_invites SET used_count = used_count + 1 WHERE code = ?",
                (clean,),
            )
            self._conn.commit()

    def upsert_invite(
        self,
        code: str,
        label: str = "",
        trial_days: int = 15,
        max_uses: Optional[int] = None,
        expires_at: Optional[str] = None,
        is_active: bool = True,
    ) -> dict[str, Any]:
        clean = code.strip().upper()[:64]
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO trial_invites (code, label, trial_days, max_uses, used_count, expires_at, is_active, created_at)
                VALUES (?, ?, ?, ?, 0, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                    label = excluded.label,
                    trial_days = excluded.trial_days,
                    max_uses = excluded.max_uses,
                    expires_at = excluded.expires_at,
                    is_active = excluded.is_active
                """,
                (clean, label[:160], int(trial_days), max_uses, expires_at, 1 if is_active else 0, now),
            )
            self._conn.commit()
            return self.get_invite(clean)  # type: ignore[return-value]

    def list_invites(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM trial_invites ORDER BY created_at DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["is_active"] = bool(d.get("is_active"))
                out.append(d)
            return out

    def upsert_waitlist_lead(
        self,
        email: str,
        full_name: str = "",
        phone: str = "",
        source: str = "",
        meta: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        clean_email = email.strip().lower()
        now = utc_now_iso()
        meta_json = json.dumps(meta or {}, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO waitlist_leads (email, full_name, phone, source, meta, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(email) DO UPDATE SET
                    full_name = CASE WHEN excluded.full_name != '' THEN excluded.full_name ELSE waitlist_leads.full_name END,
                    phone = CASE WHEN excluded.phone != '' THEN excluded.phone ELSE waitlist_leads.phone END,
                    source = CASE WHEN excluded.source != '' THEN excluded.source ELSE waitlist_leads.source END,
                    meta = excluded.meta
                """,
                (clean_email, full_name.strip()[:160], phone.strip()[:32], source.strip()[:120], meta_json, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM waitlist_leads WHERE email = ? LIMIT 1",
                (clean_email,),
            ).fetchone()
            d = dict(row) if row else {"email": clean_email}
            d["meta"] = _parse_json_obj(d.get("meta"))
            return d

    def list_waitlist_leads(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM waitlist_leads ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["meta"] = _parse_json_obj(d.get("meta"))
                out.append(d)
            return out

    def get_last_audit_event(self, user_id: int, event_type: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT event_type, details, created_at FROM audit_logs WHERE user_id = ? AND event_type = ? "
                "ORDER BY id DESC LIMIT 1",
                (int(user_id), event_type),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["details"] = _parse_json_obj(d.get("details"))
        return d

    def find_checkout_attempt(self, provider_id: str) -> Optional[dict[str, Any]]:
        pid = (provider_id or "").strip()
        if not pid:
            return None
        with self._lock:
            rows = self._conn.execute(
                "SELECT user_id, details, created_at FROM audit_logs WHERE event_type = 'BILLING_CHECKOUT_STARTED' "
                "AND details LIKE ? ORDER BY id DESC LIMIT 5",
                (f"%{pid}%",),
            ).fetchall()
        for row in rows:
            d = dict(row)
            d["details"] = _parse_json_obj(d.get("details"))
            if str(d["details"].get("provider_id") or "") == pid:
                return d
        return None

    def list_billing_customers(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT p.id AS user_id, p.email, p.full_name, p.is_blocked, p.trial_started_at,
                       p.created_at, p.last_login_at,
                       s.plan, s.status, s.expires_at, s.gateway, s.external_sub_id
                FROM profiles p
                LEFT JOIN subscriptions s ON s.user_id = p.id
                ORDER BY p.id DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def list_billing_events(self, status: str = "", limit: int = 200, with_payload: bool = False) -> list[dict[str, Any]]:
        cols = "id, source, event_id, event_type, status, detail, created_at, processed_at" + (", payload" if with_payload else "")
        with self._lock:
            if status:
                rows = self._conn.execute(
                    f"SELECT {cols} FROM billing_events WHERE status = ? ORDER BY id DESC LIMIT ?", (status, int(limit))
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT {cols} FROM billing_events ORDER BY id DESC LIMIT ?", (int(limit),)
                ).fetchall()
            return [dict(r) for r in rows]

    def get_billing_settings(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value, is_secret, updated_at, updated_by FROM billing_settings"
            ).fetchall()
        return {
            str(r["key"]): {
                "value": str(r["value"]),
                "is_secret": bool(r["is_secret"]),
                "updated_at": r["updated_at"],
                "updated_by": r["updated_by"],
            }
            for r in rows
        }

    def put_billing_setting(self, key: str, value: str, is_secret: bool, actor: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO billing_settings (key, value, is_secret, updated_at, updated_by) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, is_secret = excluded.is_secret, "
                "updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                (key, value, 1 if is_secret else 0, utc_now_iso(), actor[:120]),
            )
            self._conn.commit()

    def delete_billing_setting(self, key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM billing_settings WHERE key = ?", (key,))
            self._conn.commit()

    def add_billing_settings_audit(self, key: str, action: str, actor: str, detail: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO billing_settings_audit (key, action, actor, detail, created_at) VALUES (?, ?, ?, ?, ?)",
                (key, action, actor[:120], detail[:300], utc_now_iso()),
            )
            self._conn.commit()

    def list_billing_settings_audit(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, key, action, actor, detail, created_at FROM billing_settings_audit ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_billing_transmission(self, row: dict[str, Any]) -> int:
        vals = (
            str(row.get("direction", ""))[:3], str(row.get("method", ""))[:10], str(row.get("path", ""))[:300],
            int(row.get("status_code") or 0), str(row.get("outcome", ""))[:40], str(row.get("event_type", ""))[:80],
            str(row.get("event_id", ""))[:120], str(row.get("ip", ""))[:64], int(row.get("duration_ms") or 0),
            str(row.get("detail", ""))[:300], str(row.get("request_headers", "{}")), str(row.get("request_body", "")),
            str(row.get("response_body", "")), str(row.get("steps", "[]")), utc_now_iso(),
        )
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO billing_transmissions (direction, method, path, status_code, outcome, event_type, event_id, ip, "
                "duration_ms, detail, request_headers, request_body, response_body, steps, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                vals,
            )
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def list_billing_transmissions(self, direction: str = "", only_errors: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        where, args = [], []
        if direction in ("in", "out"):
            where.append("direction = ?")
            args.append(direction)
        if only_errors:
            where.append("(status_code >= 400 OR status_code = 0 OR outcome IN ('failed', 'claim_failed', 'invalid_json', 'invalid_token', 'error'))")
        sql = "SELECT id, direction, method, path, status_code, outcome, event_type, event_id, ip, duration_ms, detail, created_at FROM billing_transmissions" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, (*args, int(limit))).fetchall()
        return [dict(r) for r in rows]

    def get_billing_transmission(self, tid: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM billing_transmissions WHERE id = ?", (int(tid),)).fetchone()
        return dict(row) if row else None

    def prune_billing_transmissions(self, keep: int = 3000) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM billing_transmissions WHERE id <= (SELECT COALESCE(MAX(id), 0) FROM billing_transmissions) - ?",
                (int(keep),),
            )
            self._conn.commit()

    def claim_billing_event(self, source: str, event_id: str, event_type: str, payload: dict[str, Any]) -> bool:
        now = utc_now_iso()
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))[:200000]
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO billing_events (source, event_id, event_type, payload, status, created_at) "
                "VALUES (?, ?, ?, ?, 'received', ?)",
                (source, event_id, event_type[:80], raw, now),
            )
            if cur.rowcount == 1:
                self._conn.commit()
                return True
            # Já existia: só reprocessa se a tentativa anterior falhou.
            cur = self._conn.execute(
                "UPDATE billing_events SET status = 'received', detail = '', payload = ? "
                "WHERE source = ? AND event_id = ? AND status = 'failed'",
                (raw, source, event_id),
            )
            self._conn.commit()
            return cur.rowcount == 1

    def finish_billing_event(self, source: str, event_id: str, status: str, detail: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE billing_events SET status = ?, detail = ?, processed_at = ? WHERE source = ? AND event_id = ?",
                (status, detail[:300], utc_now_iso(), source, event_id),
            )
            self._conn.commit()

    def get_admin_trials_report(self) -> dict[str, Any]:
        with self._lock:
            profiles = [dict(r) for r in self._conn.execute("SELECT * FROM profiles ORDER BY id DESC").fetchall()]
            subs = [dict(r) for r in self._conn.execute("SELECT * FROM subscriptions").fetchall()]
            waitlist = self.list_waitlist_leads(limit=500)
            invites = self.list_invites()
            row_ci = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM audit_logs WHERE event_type = 'TRIAL_CONVERSION_INTENT'"
            ).fetchone()
            ci_count = int(row_ci["cnt"]) if row_ci else 0
            return _build_trials_report_from_rows(profiles, subs, waitlist, invites, ci_count)


def build_supabase_headers(api_key: str) -> dict[str, str]:
    """Monta headers PostgREST compatíveis com chaves novas (sb_secret_*) e JWT legado (service_role)."""
    clean = (api_key or "").strip()
    headers = {
        "apikey": clean,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    # Chaves novas do Supabase (sb_secret_... / sb_publishable_...) são opacas (não-JWT)
    # e devem ir apenas no header `apikey`; chaves legadas JWT (service_role) aceitam Bearer.
    if clean and not clean.startswith("sb_"):
        headers["Authorization"] = f"Bearer {clean}"
    return headers


class SupabaseRestDatabase(BaseDatabase):
    """Cliente PostgreSQL/PostgREST para Supabase via HTTPS (sem driver nativo compilado)."""

    backend_name = "supabase"

    def __init__(
        self,
        supabase_url: str,
        service_role_key: str,
        timeout: float = 8.0,
        client: Optional[httpx.Client] = None,
    ) -> None:
        self.rest_base = f"{supabase_url.rstrip('/')}/rest/v1"
        self._headers = build_supabase_headers(service_role_key)
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout, headers=self._headers)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _request(
        self,
        method: str,
        table: str,
        params: Optional[dict[str, str]] = None,
        json_body: Optional[Any] = None,
        prefer: Optional[str] = None,
    ) -> Any:
        headers = dict(self._headers)
        if prefer:
            headers["Prefer"] = prefer
        url = f"{self.rest_base}/{table.lstrip('/')}"
        resp = self._client.request(method, url, params=params, json=json_body, headers=headers)
        if resp.status_code >= 400:
            raise RuntimeError(f"Supabase PostgREST {method} {table} -> HTTP {resp.status_code}: {resp.text[:300]}")
        if not resp.content:
            return []
        try:
            return resp.json()
        except Exception:
            return []

    def _get(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        data = self._request("GET", table, params=params)
        return data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])

    def _post(
        self,
        table: str,
        payload: dict[str, Any],
        params: Optional[dict[str, str]] = None,
        prefer: str = "return=representation",
    ) -> list[dict[str, Any]]:
        data = self._request("POST", table, params=params, json_body=payload, prefer=prefer)
        return data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])

    def _patch(self, table: str, params: dict[str, str], payload: dict[str, Any]) -> list[dict[str, Any]]:
        data = self._request("PATCH", table, params=params, json_body=payload, prefer="return=representation")
        return data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])

    def _delete(self, table: str, params: dict[str, str]) -> None:
        self._request("DELETE", table, params=params, prefer="return=minimal")

    def _hydrate_profile(self, profile: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if not profile:
            return None
        uid = int(profile["id"])
        subs = self._get("subscriptions", {"user_id": f"eq.{uid}", "limit": "1"})
        terms = self._get("terms_acceptance", {"user_id": f"eq.{uid}", "order": "accepted_at.desc,id.desc", "limit": "1"})
        return _compose_user_dict(profile, subs[0] if subs else None, terms[0] if terms else None)

    def get_user_by_email(self, email: str) -> Optional[dict[str, Any]]:
        clean = (email or "").strip().lower()
        if not clean:
            return None
        rows = self._get("profiles", {"email": f"eq.{clean}", "limit": "1"})
        return self._hydrate_profile(rows[0] if rows else None)

    def get_user_by_id(self, user_id: int) -> Optional[dict[str, Any]]:
        rows = self._get("profiles", {"id": f"eq.{int(user_id)}", "limit": "1"})
        return self._hydrate_profile(rows[0] if rows else None)

    def get_user_by_mt5_login_and_token(self, account_login: int, token: str) -> Optional[dict[str, Any]]:
        clean_tok = (token or "").strip()
        if not clean_tok:
            return None
        subs = self._get("subscriptions", {"mt5_license_token": f"eq.{clean_tok}", "limit": "1"})
        if not subs:
            return None
        return self.get_user_by_id(int(subs[0]["user_id"]))

    def upsert_user(
        self,
        email: str,
        password: Optional[str] = None,
        full_name: str = "",
        cpf_masked: str = "",
        plan: str = "core",
        status: str = "active",
        expires_at: Optional[str] = None,
        mt5_account_login: Optional[int] = None,
        mt5_license_token: Optional[str] = None,
        terms_version: Optional[str] = None,
        gateway: str = "",
        external_sub_id: str = "",
    ) -> dict[str, Any]:
        clean_email = email.strip().lower()
        now = utc_now_iso()
        role = "admin" if plan == "admin" else "member"
        is_blocked = status == "blocked"
        existing = self.get_user_by_email(clean_email)

        if existing is None:
            pw = password or secrets.token_urlsafe(12)
            tok = _resolve_mt5_token(plan, None, mt5_license_token)
            prof_rows = self._post(
                "profiles",
                {
                    "email": clean_email,
                    "password_hash": hash_password(pw),
                    "full_name": full_name,
                    "cpf_masked": cpf_masked,
                    "role": role,
                    "is_blocked": is_blocked,
                    "blocked_reason": "ADMIN_BLOCK" if is_blocked else "",
                    "created_at": now,
                },
            )
            uid = int(prof_rows[0]["id"])
            self._post(
                "subscriptions",
                {
                    "user_id": uid,
                    "plan": plan,
                    "status": status,
                    "expires_at": expires_at,
                    "gateway": gateway,
                    "external_sub_id": external_sub_id,
                    "mt5_account_login": mt5_account_login,
                    "mt5_license_token": tok,
                    "updated_at": now,
                },
                params={"on_conflict": "user_id"},
                prefer="resolution=merge-duplicates,return=representation",
            )
        else:
            uid = int(existing["id"])
            new_pw_hash = hash_password(password) if password else existing["password_hash"]
            new_tok = _resolve_mt5_token(plan, existing.get("mt5_license_token"), mt5_license_token)
            prof_patch: dict[str, Any] = {
                "password_hash": new_pw_hash,
                "role": role,
                "is_blocked": is_blocked,
            }
            if full_name:
                prof_patch["full_name"] = full_name
            if cpf_masked:
                prof_patch["cpf_masked"] = cpf_masked
            if not is_blocked:
                prof_patch["blocked_reason"] = ""
            self._patch("profiles", {"id": f"eq.{uid}"}, prof_patch)

            sub_patch: dict[str, Any] = {
                "user_id": uid,
                "plan": plan,
                "status": status,
                "expires_at": expires_at,
                "mt5_license_token": new_tok,
                "updated_at": now,
                "gateway": gateway or existing.get("gateway") or "",
                "external_sub_id": external_sub_id or existing.get("external_sub_id") or "",
                "mt5_account_login": (
                    mt5_account_login if mt5_account_login is not None else existing.get("mt5_account_login")
                ),
            }
            self._post(
                "subscriptions",
                sub_patch,
                params={"on_conflict": "user_id"},
                prefer="resolution=merge-duplicates,return=representation",
            )

        if terms_version:
            self._post(
                "terms_acceptance",
                {
                    "user_id": uid,
                    "terms_version": terms_version,
                    "ip": "admin-seed",
                    "user_agent": "admin-seed",
                    "accepted_at": now,
                },
                params={"on_conflict": "user_id,terms_version"},
                prefer="resolution=merge-duplicates,return=representation",
            )

        return self.get_user_by_id(uid)  # type: ignore[return-value]

    def update_user_status(self, user_id: int, status: str) -> None:
        uid = int(user_id)
        now = utc_now_iso()
        self._patch("profiles", {"id": f"eq.{uid}"}, {"is_blocked": status == "blocked"})
        self._patch("subscriptions", {"user_id": f"eq.{uid}"}, {"status": status, "updated_at": now})

    def accept_terms(self, user_id: int, terms_version: str, ip: str, user_agent: str = "") -> dict[str, Any]:
        uid = int(user_id)
        now = utc_now_iso()
        self._post(
            "terms_acceptance",
            {
                "user_id": uid,
                "terms_version": terms_version,
                "ip": (ip or "")[:64],
                "user_agent": _clean_ua(user_agent),
                "accepted_at": now,
            },
            params={"on_conflict": "user_id,terms_version"},
            prefer="resolution=merge-duplicates,return=representation",
        )
        return self.get_user_by_id(uid)  # type: ignore[return-value]

    def record_login_and_check_abuse(
        self,
        user_id: int,
        session_id: str,
        ip: str,
        device_fp: str,
        user_agent: str,
        max_switches: int,
        trading_day: Optional[str] = None,
        exempt_from_block: bool = False,
    ) -> dict[str, Any]:
        uid = int(user_id)
        day = trading_day or brt_today_str()
        now = utc_now_iso()
        clean_ip = _clean_ip(ip)
        clean_fp = _clean_fp(device_fp)
        clean_ua = _clean_ua(user_agent)

        self._patch("profiles", {"id": f"eq.{uid}"}, {"last_login_at": now})
        self._patch(
            "active_sessions",
            {"user_id": f"eq.{uid}", "is_active": "eq.true"},
            {"is_active": False, "revoked_reason": "SESSION_REPLACED", "revoked_at": now},
        )
        self._post(
            "active_sessions",
            {
                "user_id": uid,
                "session_id": session_id,
                "ip": clean_ip,
                "device_fp": clean_fp,
                "user_agent": clean_ua,
                "trading_day": day,
                "is_active": True,
                "created_at": now,
            },
        )
        rows = self._get(
            "active_sessions",
            {
                "select": "ip,device_fp",
                "user_id": f"eq.{uid}",
                "trading_day": f"eq.{day}",
                "order": "id.asc",
            },
        )
        stats = _compute_switch_stats(rows, max_switches)
        if exempt_from_block:
            stats["blocked"] = False
        if stats["blocked"]:
            self._patch(
                "profiles",
                {"id": f"eq.{uid}"},
                {"is_blocked": True, "blocked_reason": "ABUSE_DEVICE_SWITCHES"},
            )
            self._patch(
                "subscriptions",
                {"user_id": f"eq.{uid}"},
                {"status": "blocked", "updated_at": now},
            )
            self._patch(
                "active_sessions",
                {"user_id": f"eq.{uid}", "is_active": "eq.true"},
                {"is_active": False, "revoked_reason": "ABUSE_BLOCKED", "revoked_at": now},
            )
            self.log_audit(
                user_id=uid,
                event_type="ABUSE_BLOCKED",
                ip=clean_ip,
                device_fp=clean_fp,
                user_agent=clean_ua,
                trading_day=day,
                resolved=False,
                details={
                    "switch_count": stats["switches"],
                    "distinct_ips": stats["distinct_ips"],
                    "distinct_fps": stats["distinct_fps"],
                    "action_taken": "blocked",
                },
            )
        return {"trading_day": day, **stats}

    def set_active_session(
        self,
        user_id: int,
        session_id: str,
        ip: str,
        device_fp: str,
        user_agent: str = "",
        trading_day: Optional[str] = None,
    ) -> None:
        uid = int(user_id)
        now = utc_now_iso()
        day = trading_day or brt_today_str()
        self._patch(
            "active_sessions",
            {"user_id": f"eq.{uid}", "is_active": "eq.true", "session_id": f"neq.{session_id}"},
            {"is_active": False, "revoked_reason": "SESSION_REPLACED", "revoked_at": now},
        )
        existing = self._get(
            "active_sessions",
            {"select": "id", "user_id": f"eq.{uid}", "session_id": f"eq.{session_id}", "limit": "1"},
        )
        if existing:
            self._patch(
                "active_sessions",
                {"id": f"eq.{existing[0]['id']}"},
                {"is_active": True, "revoked_reason": "", "revoked_at": None},
            )
        else:
            self._post(
                "active_sessions",
                {
                    "user_id": uid,
                    "session_id": session_id,
                    "ip": _clean_ip(ip),
                    "device_fp": _clean_fp(device_fp),
                    "user_agent": _clean_ua(user_agent),
                    "trading_day": day,
                    "is_active": True,
                    "created_at": now,
                },
            )

    def clear_active_session(self, user_id: int, reason: str = "REVOKED") -> None:
        now = utc_now_iso()
        self._patch(
            "active_sessions",
            {"user_id": f"eq.{int(user_id)}", "is_active": "eq.true"},
            {"is_active": False, "revoked_reason": reason[:64], "revoked_at": now},
        )

    def get_active_session(self, user_id: int) -> Optional[dict[str, Any]]:
        rows = self._get(
            "active_sessions",
            {
                "select": "session_id,ip,device_fp,created_at",
                "user_id": f"eq.{int(user_id)}",
                "is_active": "eq.true",
                "order": "id.desc",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def log_audit(
        self,
        user_id: Optional[int],
        event_type: str,
        ip: str = "",
        device_fp: str = "",
        user_agent: str = "",
        details: Optional[dict[str, Any]] = None,
        trading_day: Optional[str] = None,
        resolved: bool = False,
    ) -> None:
        self._post(
            "audit_logs",
            {
                "user_id": int(user_id) if user_id is not None else None,
                "event_type": event_type,
                "ip": (ip or "")[:64],
                "device_fp": (device_fp or "")[:128],
                "user_agent": _clean_ua(user_agent),
                "trading_day": trading_day or brt_today_str(),
                "details": details or {},
                "resolved": bool(resolved),
                "created_at": utc_now_iso(),
            },
            prefer="return=minimal",
        )

    def unblock_user(self, user_id: int) -> Optional[dict[str, Any]]:
        uid = int(user_id)
        existing = self.get_user_by_id(uid)
        if not existing:
            return None
        day = brt_today_str()
        now = utc_now_iso()
        self._patch("profiles", {"id": f"eq.{uid}"}, {"is_blocked": False, "blocked_reason": ""})
        self._patch("subscriptions", {"user_id": f"eq.{uid}"}, {"status": "active", "updated_at": now})
        self._patch(
            "audit_logs",
            {"user_id": f"eq.{uid}", "event_type": "eq.ABUSE_BLOCKED", "resolved": "eq.false"},
            {"resolved": True},
        )
        self._delete("active_sessions", {"user_id": f"eq.{uid}", "trading_day": f"eq.{day}"})
        self.log_audit(uid, "ADMIN_UNBLOCK", trading_day=day, resolved=True, details={"action": "unblocked"})
        return self.get_user_by_id(uid)

    def update_producer_heartbeat(self, producer_id: str, role: str, payload_bytes: int, status: str) -> None:
        self._post(
            "producer_heartbeats",
            {
                "producer_id": producer_id,
                "role": role,
                "last_seen_ts": time.time(),
                "payload_bytes": int(payload_bytes),
                "status": status,
            },
            params={"on_conflict": "producer_id"},
            prefer="resolution=merge-duplicates,return=minimal",
        )

    def get_primary_heartbeat(self) -> Optional[dict[str, Any]]:
        rows = self._get(
            "producer_heartbeats",
            {"role": "eq.primary", "order": "last_seen_ts.desc", "limit": "1"},
        )
        return rows[0] if rows else None

    def get_latest_active_heartbeat(self) -> Optional[dict[str, Any]]:
        rows = self._get(
            "producer_heartbeats",
            {"status": "eq.active", "order": "last_seen_ts.desc", "limit": "1"},
        )
        if rows:
            return rows[0]
        rows = self._get("producer_heartbeats", {"order": "last_seen_ts.desc", "limit": "1"})
        return rows[0] if rows else None

    def get_admin_overview(self) -> dict[str, Any]:
        profiles = self._get(
            "profiles",
            {"select": "id,email,full_name,is_blocked,created_at,last_login_at", "order": "id.desc", "limit": "100"},
        )
        subs = self._get("subscriptions", {"select": "user_id,plan,status,expires_at,mt5_account_login"})
        terms = self._get(
            "terms_acceptance",
            {"select": "user_id,terms_version,accepted_at", "order": "accepted_at.desc,id.desc"},
        )
        flags = self._get(
            "audit_logs",
            {"event_type": "eq.ABUSE_BLOCKED", "resolved": "eq.false", "order": "id.desc", "limit": "50"},
        )
        hbs = self._get("producer_heartbeats", {"order": "last_seen_ts.desc"})

        sub_by_uid = {int(s["user_id"]): s for s in subs if s.get("user_id") is not None}
        term_by_uid: dict[int, dict[str, Any]] = {}
        for t in terms:
            uid = t.get("user_id")
            if uid is not None and int(uid) not in term_by_uid:
                term_by_uid[int(uid)] = t
        email_by_uid = {int(p["id"]): str(p.get("email") or "") for p in profiles if p.get("id") is not None}

        summary_counts: dict[tuple[str, str], int] = {}
        users_out: list[dict[str, Any]] = []
        for p in profiles:
            uid = int(p["id"])
            s = sub_by_uid.get(uid, {})
            t = term_by_uid.get(uid, {})
            plan = str(s.get("plan") or "none")
            status = "blocked" if p.get("is_blocked") else str(s.get("status") or "suspended")
            summary_counts[(plan, status)] = summary_counts.get((plan, status), 0) + 1
            users_out.append(
                {
                    "id": uid,
                    "email": p["email"],
                    "full_name": p.get("full_name") or "",
                    "plan": plan,
                    "status": status,
                    "expires_at": s.get("expires_at"),
                    "terms_version": t.get("terms_version") or "",
                    "mt5_account_login": s.get("mt5_account_login"),
                    "last_login_at": p.get("last_login_at"),
                }
            )

        summary_out = [{"plan": k[0], "status": k[1], "cnt": v} for k, v in summary_counts.items()]
        flags_out = [
            _build_abuse_flag_entry(f, email_by_uid.get(int(f["user_id"]), "") if f.get("user_id") else "")
            for f in flags
        ]
        return {
            "summary": summary_out,
            "users": users_out,
            "open_abuse_flags": flags_out,
            "producers": hbs,
        }

    def get_user_by_canonical_email(self, email_canonical: str) -> Optional[dict[str, Any]]:
        clean = (email_canonical or "").strip().lower()
        if not clean:
            return None
        rows = self._get("profiles", {"email_canonical": f"eq.{clean}", "limit": "1"})
        if rows:
            return self._hydrate_profile(rows[0])
        return self.get_user_by_email(clean)

    def get_user_by_phone(self, phone: str) -> Optional[dict[str, Any]]:
        clean = (phone or "").strip()
        if not clean:
            return None
        rows = self._get("profiles", {"phone": f"eq.{clean}", "limit": "1"})
        return self._hydrate_profile(rows[0] if rows else None)

    def count_active_trials(self) -> int:
        now = datetime.now(timezone.utc)
        subs = self._get(
            "subscriptions",
            {"select": "user_id,expires_at", "plan": "eq.trial", "status": "eq.active"},
        )
        if not subs:
            return 0
        blocked_rows = self._get("profiles", {"select": "id", "is_blocked": "eq.true"})
        blocked_ids = {int(r["id"]) for r in blocked_rows if r.get("id") is not None}
        active = 0
        for s in subs:
            uid = s.get("user_id")
            if uid is not None and int(uid) in blocked_ids:
                continue
            exp = _parse_iso_dt_utc(s.get("expires_at"))
            if exp is None or exp > now:
                active += 1
        return active

    def count_recent_trial_registrations(self, ip: str, device_fp: str) -> dict[str, int]:
        rows = self._get(
            "audit_logs",
            {
                "select": "ip,device_fp,created_at",
                "event_type": "eq.TRIAL_ACTIVATED",
                "order": "id.desc",
                "limit": "500",
            },
        )
        return _compute_recent_trial_counts(rows, ip, device_fp)

    def create_trial_user(
        self,
        email: str,
        email_canonical: str,
        password: str,
        full_name: str,
        phone: str,
        trial_days: int,
        terms_version: str,
        ip: str,
        user_agent: str = "",
        acquisition_source: str = "",
        acquisition_meta: Optional[dict[str, Any]] = None,
        gateway: str = "trial_self_serve",
        external_sub_id: str = "",
    ) -> dict[str, Any]:
        clean_email = email.strip().lower()
        clean_canon = (email_canonical or canonicalize_email(clean_email)).strip().lower()
        now_dt = datetime.now(timezone.utc).replace(microsecond=0)
        now = now_dt.isoformat()
        expires_at = ((now_dt + timedelta(days=int(trial_days))) if int(trial_days) > 0 else (now_dt - timedelta(seconds=1))).isoformat()  # 0 dia: nasce sem acesso (só assinar)
        clean_ip = _clean_ip(ip)
        clean_ua = _clean_ua(user_agent)

        prof_rows = self._post(
            "profiles",
            {
                "email": clean_email,
                "password_hash": hash_password(password),
                "full_name": full_name.strip()[:160],
                "cpf_masked": "",
                "phone": phone.strip()[:32],
                "email_canonical": clean_canon,
                "trial_started_at": now,
                "acquisition_source": acquisition_source.strip()[:120],
                "acquisition_meta": acquisition_meta or {},
                "role": "member",
                "is_blocked": False,
                "blocked_reason": "",
                "created_at": now,
                "last_login_at": now,
            },
        )
        uid = int(prof_rows[0]["id"])
        self._post(
            "subscriptions",
            {
                "user_id": uid,
                "plan": "trial",
                "status": "active",
                "expires_at": expires_at,
                "gateway": gateway[:64],
                "external_sub_id": external_sub_id[:128],
                "mt5_account_login": None,
                "mt5_license_token": "",
                "updated_at": now,
            },
            params={"on_conflict": "user_id"},
            prefer="resolution=merge-duplicates,return=representation",
        )
        if terms_version:
            self._post(
                "terms_acceptance",
                {
                    "user_id": uid,
                    "terms_version": terms_version,
                    "ip": clean_ip,
                    "user_agent": clean_ua,
                    "accepted_at": now,
                },
                params={"on_conflict": "user_id,terms_version"},
                prefer="resolution=merge-duplicates,return=representation",
            )
        return self.get_user_by_id(uid)  # type: ignore[return-value]

    def extend_user_subscription(self, user_id: int, extra_days: int) -> Optional[dict[str, Any]]:
        uid = int(user_id)
        existing = self.get_user_by_id(uid)
        if not existing:
            return None
        now_dt = datetime.now(timezone.utc).replace(microsecond=0)
        curr_exp = _parse_iso_dt_utc(existing.get("expires_at"))
        base_dt = curr_exp if (curr_exp is not None and curr_exp > now_dt) else now_dt
        new_exp = (base_dt + timedelta(days=max(1, int(extra_days)))).isoformat()
        patch_body: dict[str, Any] = {"expires_at": new_exp, "updated_at": now_dt.isoformat()}
        if not existing.get("is_blocked"):
            patch_body["status"] = "active"
        self._patch("subscriptions", {"user_id": f"eq.{uid}"}, patch_body)
        return self.get_user_by_id(uid)

    def get_invite(self, code: str) -> Optional[dict[str, Any]]:
        clean = (code or "").strip().upper()
        if not clean:
            return None
        rows = self._get("trial_invites", {"code": f"eq.{clean}", "limit": "1"})
        if not rows:
            return None
        d = dict(rows[0])
        d["is_active"] = bool(d.get("is_active"))
        return d

    def increment_invite_usage(self, code: str) -> None:
        clean = (code or "").strip().upper()
        if not clean:
            return
        inv = self.get_invite(clean)
        if inv:
            self._patch(
                "trial_invites",
                {"code": f"eq.{clean}"},
                {"used_count": int(inv.get("used_count") or 0) + 1},
            )

    def upsert_invite(
        self,
        code: str,
        label: str = "",
        trial_days: int = 15,
        max_uses: Optional[int] = None,
        expires_at: Optional[str] = None,
        is_active: bool = True,
    ) -> dict[str, Any]:
        clean = code.strip().upper()[:64]
        existing = self.get_invite(clean)
        now = utc_now_iso()
        if existing:
            rows = self._patch(
                "trial_invites",
                {"code": f"eq.{clean}"},
                {
                    "label": label[:160],
                    "trial_days": int(trial_days),
                    "max_uses": max_uses,
                    "expires_at": expires_at,
                    "is_active": bool(is_active),
                },
            )
            row = rows[0] if rows else existing
        else:
            rows = self._post(
                "trial_invites",
                {
                    "code": clean,
                    "label": label[:160],
                    "trial_days": int(trial_days),
                    "max_uses": max_uses,
                    "used_count": 0,
                    "expires_at": expires_at,
                    "is_active": bool(is_active),
                    "created_at": now,
                },
                params={"on_conflict": "code"},
                prefer="resolution=merge-duplicates,return=representation",
            )
            row = rows[0]
        row["is_active"] = bool(row.get("is_active"))
        return row

    def list_invites(self) -> list[dict[str, Any]]:
        rows = self._get("trial_invites", {"order": "created_at.desc"})
        for r in rows:
            r["is_active"] = bool(r.get("is_active"))
        return rows

    def upsert_waitlist_lead(
        self,
        email: str,
        full_name: str = "",
        phone: str = "",
        source: str = "",
        meta: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        clean_email = email.strip().lower()
        now = utc_now_iso()
        existing = self._get("waitlist_leads", {"email": f"eq.{clean_email}", "limit": "1"})
        if existing:
            cur = existing[0]
            patch_data = {
                "full_name": full_name.strip()[:160] or cur.get("full_name") or "",
                "phone": phone.strip()[:32] or cur.get("phone") or "",
                "source": source.strip()[:120] or cur.get("source") or "",
                "meta": meta if meta is not None else _parse_json_obj(cur.get("meta")),
            }
            rows = self._patch("waitlist_leads", {"email": f"eq.{clean_email}"}, patch_data)
            return rows[0] if rows else cur
        rows = self._post(
            "waitlist_leads",
            {
                "email": clean_email,
                "full_name": full_name.strip()[:160],
                "phone": phone.strip()[:32],
                "source": source.strip()[:120],
                "meta": meta or {},
                "created_at": now,
            },
            params={"on_conflict": "email"},
            prefer="resolution=merge-duplicates,return=representation",
        )
        return rows[0]

    def list_waitlist_leads(self, limit: int = 200) -> list[dict[str, Any]]:
        return self._get("waitlist_leads", {"order": "id.desc", "limit": str(int(limit))})

    def get_last_audit_event(self, user_id: int, event_type: str) -> Optional[dict[str, Any]]:
        rows = self._get(
            "audit_logs",
            {
                "user_id": f"eq.{int(user_id)}",
                "event_type": f"eq.{event_type}",
                "select": "event_type,details,created_at",
                "order": "id.desc",
                "limit": "1",
            },
        )
        if not rows:
            return None
        d = dict(rows[0])
        d["details"] = _parse_json_obj(d.get("details"))
        return d

    def find_checkout_attempt(self, provider_id: str) -> Optional[dict[str, Any]]:
        pid = (provider_id or "").strip()
        if not pid:
            return None
        rows = self._get(
            "audit_logs",
            {
                "event_type": "eq.BILLING_CHECKOUT_STARTED",
                "details": f"ilike.*{pid}*",
                "select": "user_id,details,created_at",
                "order": "id.desc",
                "limit": "5",
            },
        )
        for row in rows or []:
            d = dict(row)
            d["details"] = _parse_json_obj(d.get("details"))
            if str(d["details"].get("provider_id") or "") == pid:
                return d
        return None

    def list_billing_customers(self) -> list[dict[str, Any]]:
        profiles = self._get(
            "profiles",
            {
                "select": "id,email,full_name,is_blocked,trial_started_at,created_at,last_login_at",
                "order": "id.desc",
                "limit": "5000",
            },
        )
        subs = {
            int(r["user_id"]): r
            for r in self._get(
                "subscriptions",
                {"select": "user_id,plan,status,expires_at,gateway,external_sub_id", "limit": "5000"},
            )
        }
        out = []
        for p in profiles:
            sub = subs.get(int(p["id"]), {})
            out.append(
                {
                    "user_id": p["id"],
                    "email": p.get("email"),
                    "full_name": p.get("full_name"),
                    "is_blocked": p.get("is_blocked"),
                    "trial_started_at": p.get("trial_started_at"),
                    "created_at": p.get("created_at"),
                    "last_login_at": p.get("last_login_at"),
                    "plan": sub.get("plan"),
                    "status": sub.get("status"),
                    "expires_at": sub.get("expires_at"),
                    "gateway": sub.get("gateway"),
                    "external_sub_id": sub.get("external_sub_id"),
                }
            )
        return out

    def list_billing_events(self, status: str = "", limit: int = 200, with_payload: bool = False) -> list[dict[str, Any]]:
        params = {
            "select": "id,source,event_id,event_type,status,detail,created_at,processed_at" + (",payload" if with_payload else ""),
            "order": "id.desc",
            "limit": str(int(limit)),
        }
        if status:
            params["status"] = f"eq.{status}"
        return self._get("billing_events", params)

    def get_billing_settings(self) -> dict[str, dict[str, Any]]:
        rows = self._get("billing_settings", {"select": "key,value,is_secret,updated_at,updated_by"})
        return {
            str(r["key"]): {
                "value": str(r.get("value") or ""),
                "is_secret": bool(r.get("is_secret")),
                "updated_at": r.get("updated_at"),
                "updated_by": r.get("updated_by") or "",
            }
            for r in rows
        }

    def put_billing_setting(self, key: str, value: str, is_secret: bool, actor: str) -> None:
        self._post(
            "billing_settings",
            {"key": key, "value": value, "is_secret": bool(is_secret), "updated_at": utc_now_iso(), "updated_by": actor[:120]},
            params={"on_conflict": "key"},
            prefer="resolution=merge-duplicates,return=minimal",
        )

    def delete_billing_setting(self, key: str) -> None:
        self._delete("billing_settings", {"key": f"eq.{key}"})

    def add_billing_settings_audit(self, key: str, action: str, actor: str, detail: str = "") -> None:
        self._post(
            "billing_settings_audit",
            {"key": key, "action": action, "actor": actor[:120], "detail": detail[:300], "created_at": utc_now_iso()},
            prefer="return=minimal",
        )

    def list_billing_settings_audit(self, limit: int = 30) -> list[dict[str, Any]]:
        return self._get(
            "billing_settings_audit",
            {"select": "id,key,action,actor,detail,created_at", "order": "id.desc", "limit": str(int(limit))},
        )

    def add_billing_transmission(self, row: dict[str, Any]) -> int:
        payload = {
            "direction": str(row.get("direction", ""))[:3], "method": str(row.get("method", ""))[:10],
            "path": str(row.get("path", ""))[:300], "status_code": int(row.get("status_code") or 0),
            "outcome": str(row.get("outcome", ""))[:40], "event_type": str(row.get("event_type", ""))[:80],
            "event_id": str(row.get("event_id", ""))[:120], "ip": str(row.get("ip", ""))[:64],
            "duration_ms": int(row.get("duration_ms") or 0), "detail": str(row.get("detail", ""))[:300],
            "request_headers": str(row.get("request_headers", "{}")), "request_body": str(row.get("request_body", "")),
            "response_body": str(row.get("response_body", "")), "steps": str(row.get("steps", "[]")),
            "created_at": utc_now_iso(),
        }
        rows = self._post("billing_transmissions", payload)
        return int(rows[0]["id"]) if rows else 0

    def list_billing_transmissions(self, direction: str = "", only_errors: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        params = {"select": "id,direction,method,path,status_code,outcome,event_type,event_id,ip,duration_ms,detail,created_at", "order": "id.desc", "limit": str(int(limit))}
        if direction in ("in", "out"):
            params["direction"] = f"eq.{direction}"
        if only_errors:
            params["or"] = "(status_code.gte.400,status_code.eq.0,outcome.in.(failed,claim_failed,invalid_json,invalid_token,error))"
        return self._get("billing_transmissions", params)

    def get_billing_transmission(self, tid: int) -> Optional[dict[str, Any]]:
        rows = self._get("billing_transmissions", {"id": f"eq.{int(tid)}", "limit": "1"})
        return rows[0] if rows else None

    def prune_billing_transmissions(self, keep: int = 3000) -> None:
        newest = self._get("billing_transmissions", {"select": "id", "order": "id.desc", "limit": "1"})
        if newest:
            self._delete("billing_transmissions", {"id": f"lte.{int(newest[0]['id']) - int(keep)}"})

    def claim_billing_event(self, source: str, event_id: str, event_type: str, payload: dict[str, Any]) -> bool:
        row = {
            "source": source,
            "event_id": event_id,
            "event_type": event_type[:80],
            "payload": payload,
            "status": "received",
            "created_at": utc_now_iso(),
        }
        inserted = self._post(
            "billing_events",
            row,
            params={"on_conflict": "source,event_id"},
            prefer="resolution=ignore-duplicates,return=representation",
        )
        if inserted:
            return True
        retried = self._patch(
            "billing_events",
            {"source": f"eq.{source}", "event_id": f"eq.{event_id}", "status": "eq.failed"},
            {"status": "received", "detail": "", "payload": payload},
        )
        return bool(retried)

    def finish_billing_event(self, source: str, event_id: str, status: str, detail: str = "") -> None:
        self._patch(
            "billing_events",
            {"source": f"eq.{source}", "event_id": f"eq.{event_id}"},
            {"status": status, "detail": detail[:300], "processed_at": utc_now_iso()},
        )

    def get_admin_trials_report(self) -> dict[str, Any]:
        profiles = self._get(
            "profiles",
            {
                "select": "id,email,full_name,phone,email_canonical,trial_started_at,acquisition_source,acquisition_meta,is_blocked,created_at,last_login_at",
                "order": "id.desc",
                "limit": "1000",
            },
        )
        subs = self._get(
            "subscriptions",
            {"select": "user_id,plan,status,expires_at,gateway"},
        )
        waitlist = self.list_waitlist_leads(limit=500)
        invites = self.list_invites()
        ci_rows = self._get(
            "audit_logs",
            {"select": "id", "event_type": "eq.TRIAL_CONVERSION_INTENT", "limit": "1000"},
        )
        return _build_trials_report_from_rows(profiles, subs, waitlist, invites, len(ci_rows))


Database = SQLiteDatabase


def create_database(settings) -> BaseDatabase:
    if getattr(settings, "supabase_url", "") and getattr(settings, "supabase_service_role_key", ""):
        return SupabaseRestDatabase(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key,
        )
    return SQLiteDatabase(settings.db_path)
