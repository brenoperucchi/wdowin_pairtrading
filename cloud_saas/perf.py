# -*- coding: utf-8 -*-
"""Medição de velocidade do painel no navegador de quem usa (Admin > Velocidade).

O front agrega, a cada ~60 s, o tempo das chamadas à API, o intervalo entre atualizações dos dados na tela e as
tarefas longas do JavaScript, e envia um resumo pequeno. Aqui o resumo é validado (nada do que vem do navegador é
confiável), guardado por 48 h no store (RAM/Upstash, sem migration) e agregado por pessoa e aparelho para a tela de
administração. Só guarda números: sem corpo de resposta, sem preços, sem URL com parâmetros.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Optional

from fastapi import Depends, Query, Request
from pydantic import BaseModel, Field

STORE_KEY = "perf:samples"
TTL_SEC = 48 * 3600
MAX_SAMPLES = 3000  # teto global: ~2 pessoas a 1/min por 48 h são ~6 mil; com teto, as mais antigas saem
MAX_ENDPOINTS = 14
MAX_MS = 600_000.0

# Limiares da leitura (ms). Atualização "boa" = polling de 2,5 s + rede; passou de 5 s no p95 já se percebe a demora.
UPDATE_P95_WARN_MS = 5_000.0
UPDATE_P95_BAD_MS = 9_000.0
ENDPOINT_P95_SLOW_MS = 1_500.0
LONGTASK_SLOW_MS = 200.0

_lock = threading.Lock()


class _Stat(BaseModel):
    n: int = Field(default=0, ge=0, le=100_000)
    p50: float = Field(default=0.0, ge=0, le=MAX_MS)
    p95: float = Field(default=0.0, ge=0, le=MAX_MS)
    max: float = Field(default=0.0, ge=0, le=MAX_MS)
    kb: float = Field(default=0.0, ge=0, le=100_000)  # tamanho médio da resposta
    err: int = Field(default=0, ge=0, le=100_000)  # respostas com erro (status >= 400)


class PerfSample(BaseModel):
    page: str = Field(default="", max_length=60)
    device: str = Field(default="", max_length=60)
    conn: str = Field(default="", max_length=30)  # ex.: "4g · rtt 100 ms"
    window_sec: float = Field(default=60.0, ge=1, le=3600)
    visible_sec: float = Field(default=0.0, ge=0, le=3600)
    endpoints: dict[str, _Stat] = Field(default_factory=dict)
    update: _Stat = Field(default_factory=_Stat)  # intervalo entre atualizações do dado na tela
    longtasks: _Stat = Field(default_factory=_Stat)  # tarefas longas do JavaScript (>50 ms)


_ID_RE = re.compile(r"/\d+")
_CLEAN_RE = re.compile(r"[^A-Za-z0-9_\-/.:{}]")
_LABEL_RE = re.compile(r"[^A-Za-z0-9_\-/.:·+ ]")  # rótulos de aparelho e conexão: letras, números e "·"


def endpoint_name(raw: str) -> str:
    """Nome estável de um endpoint: sem domínio, sem parâmetros, ids numéricos viram {id}."""
    s = str(raw or "").split("?")[0].split("#")[0]
    s = re.sub(r"^https?://[^/]+", "", s)
    s = _ID_RE.sub("/{id}", s)
    return _CLEAN_RE.sub("", s)[:80]


def clean_sample(body: PerfSample, *, user: dict[str, Any], now: Optional[float] = None) -> dict[str, Any]:
    eps = {}
    for raw, st in list(body.endpoints.items())[:MAX_ENDPOINTS]:
        name = endpoint_name(raw)
        if name and st.n > 0:
            eps[name] = st.model_dump()
    return {
        "ts": float(now if now is not None else time.time()),
        "uid": int(user.get("id") or 0),
        "email": str(user.get("email") or "")[:120],
        "device": _LABEL_RE.sub("", body.device).strip()[:60],
        "conn": _LABEL_RE.sub("", body.conn).strip()[:30],
        "page": endpoint_name(body.page),
        "window_sec": body.window_sec,
        "visible_sec": body.visible_sec,
        "endpoints": eps,
        "update": body.update.model_dump(),
        "longtasks": body.longtasks.model_dump(),
    }


def append_sample(store: Any, sample: dict[str, Any]) -> None:
    with _lock:
        rows = store.get_json(STORE_KEY) or []
        rows.append(sample)
        cutoff = sample["ts"] - TTL_SEC
        rows = [r for r in rows if r.get("ts", 0) >= cutoff][-MAX_SAMPLES:]
        store.set_json(STORE_KEY, rows, ttl_sec=TTL_SEC)


def _merge(stats: list[dict[str, Any]]) -> dict[str, Any]:
    """Junta várias janelas de 60 s. A mediana é a média ponderada pelo n; o p95 é o pior p95 (conservador)."""
    n = sum(int(s.get("n", 0)) for s in stats)
    if n <= 0:
        return {"n": 0, "p50": 0.0, "p95": 0.0, "max": 0.0, "kb": 0.0, "err": 0}
    w = lambda k: sum(float(s.get(k, 0)) * int(s.get("n", 0)) for s in stats) / n  # noqa: E731
    return {
        "n": n,
        "p50": round(w("p50"), 1),
        "p95": round(max(float(s.get("p95", 0)) for s in stats if s.get("n")), 1),
        "max": round(max(float(s.get("max", 0)) for s in stats if s.get("n")), 1),
        "kb": round(w("kb"), 1),
        "err": sum(int(s.get("err", 0)) for s in stats),
    }


def verdict(update: dict[str, Any], endpoints: dict[str, dict[str, Any]], longtasks: dict[str, Any]) -> str:
    """Onde está a demora. ok | rede_api | front | cadencia | sem_dados."""
    if update.get("n", 0) < 3 and not endpoints:
        return "sem_dados"
    slow_ep = max((e.get("p95", 0) for e in endpoints.values()), default=0)
    if update.get("p95", 0) <= UPDATE_P95_WARN_MS:
        return "ok"
    if slow_ep > ENDPOINT_P95_SLOW_MS:
        return "rede_api"  # a resposta demora para chegar: rede do usuário ou API/nuvem
    if longtasks.get("n", 0) > 0 and longtasks.get("max", 0) > LONGTASK_SLOW_MS:
        return "front"  # a resposta é rápida, mas o JavaScript trava a tela
    return "cadencia"  # rede e JS ok, e mesmo assim o dado novo demora: o dado chega velho (publicador/feed)


def summarize(rows: list[dict[str, Any]], *, minutes: int, now: Optional[float] = None) -> dict[str, Any]:
    now = float(now if now is not None else time.time())
    since = now - minutes * 60
    rows = [r for r in rows if r.get("ts", 0) >= since]
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((r.get("email", ""), r.get("device", "")), []).append(r)
    out = []
    for (email, device), rs in groups.items():
        eps: dict[str, list[dict[str, Any]]] = {}
        for r in rs:
            for name, st in r.get("endpoints", {}).items():
                eps.setdefault(name, []).append(st)
        merged_eps = {k: _merge(v) for k, v in eps.items()}
        upd = _merge([r.get("update", {}) for r in rs])
        lt = _merge([r.get("longtasks", {}) for r in rs])
        last = max(rs, key=lambda r: r["ts"])
        out.append({
            "email": email,
            "device": device,
            "conn": last.get("conn", ""),
            "page": last.get("page", ""),
            "samples": len(rs),
            "last_ts": last["ts"],
            "last_age_sec": round(now - last["ts"], 1),
            "update": upd,
            "longtasks": lt,
            "endpoints": merged_eps,
            "verdict": verdict(upd, merged_eps, lt),
        })
    out.sort(key=lambda g: g["last_ts"], reverse=True)
    all_eps: dict[str, list[dict[str, Any]]] = {}
    for g in out:
        for name, st in g["endpoints"].items():
            all_eps.setdefault(name, []).append(st)
    return {
        "ok": True,
        "minutes": minutes,
        "now": now,
        "sample_count": len(rows),
        "groups": out,
        "endpoints": sorted(({"name": k, **_merge(v)} for k, v in all_eps.items()), key=lambda e: -e["p95"]),
        "thresholds": {
            "update_p95_warn_ms": UPDATE_P95_WARN_MS,
            "update_p95_bad_ms": UPDATE_P95_BAD_MS,
            "endpoint_p95_slow_ms": ENDPOINT_P95_SLOW_MS,
            "longtask_slow_ms": LONGTASK_SLOW_MS,
        },
    }


def register_perf(app: Any, *, store: Any, auth_user: Any, admin_dep: Any) -> None:
    """Rotas: POST /api/v1/perf/sample (qualquer login) e GET /api/v1/admin/perf (admin)."""

    @app.post("/api/v1/perf/sample")
    def perf_sample(body: PerfSample, request: Request, user: dict = Depends(auth_user)):
        append_sample(store, clean_sample(body, user=user))
        return {"ok": True}

    @app.get("/api/v1/admin/perf", dependencies=[Depends(admin_dep)])
    def admin_perf(minutes: int = Query(default=60, ge=5, le=2880)):
        return summarize(store.get_json(STORE_KEY) or [], minutes=minutes)
