# -*- coding: utf-8 -*-
"""Registro de transmissão da Asaas (Pagamentos > Asaas > Requisições).

Guarda um registro por pedido: o que a Asaas nos enviou no webhook (aceito OU recusado) e o que nós enviamos a ela.
O detalhe de cada registro mostra cabeçalhos seguros, corpo, resposta e os passos do processamento.

Regra de ouro: nada sensível vai para o registro. Token, chave, CPF/CNPJ, e-mail, telefone e nome são mascarados
antes de gravar (`redact`), os cabeçalhos entram por lista de permitidos e os textos têm tamanho máximo.
Gravar o registro NUNCA pode derrubar o webhook: qualquer falha aqui é engolida (a Asaas pausa a fila se
receber erro).
"""

from __future__ import annotations

import json
import re
import threading
from typing import Any, Optional

MAX_BODY_CHARS = 8000
KEEP_ROWS = 3000
PRUNE_EVERY = 100
MASK = "***"

_SENSITIVE_KEYS = {
    "access_token", "accesstoken", "asaas-access-token", "authtoken", "token", "apikey", "api_key", "authorization",
    "cpfcnpj", "cpf", "cnpj", "email", "phone", "mobilephone", "name", "customername", "address", "addressnumber",
    "postalcode", "birthdate", "holdername", "number", "ccv", "expirymonth", "expiryyear", "creditcardtoken",
    "balance", "totalbalance",
}
_SAFE_HEADERS = ("content-type", "user-agent", "content-length", "x-forwarded-for", "cf-connecting-ip")
_KEY_LIKE = re.compile(r"\$aact_[A-Za-z0-9_\-:=.$]+")


def redact(value: Any) -> Any:
    """Cópia do objeto com os campos sensíveis trocados por `***` (em qualquer nível)."""
    if isinstance(value, dict):
        return {k: (MASK if str(k).lower() in _SENSITIVE_KEYS and v not in (None, "") else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _KEY_LIKE.sub(MASK, value)
    return value


def clip(text: str, limit: int = MAX_BODY_CHARS) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + f"… (cortado, {len(text)} caracteres)"


def dump(value: Any) -> str:
    """Texto legível e mascarado de um corpo (JSON ou texto)."""
    if value is None or value == "":
        return ""
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return clip(_KEY_LIKE.sub(MASK, value))
    return clip(json.dumps(redact(value), ensure_ascii=False, indent=2, sort_keys=True))


def safe_headers(headers: Any, token_state: Optional[str] = None) -> dict[str, str]:
    """Só cabeçalhos da lista de permitidos. O token nunca entra: no lugar vai o resultado da conferência."""
    out: dict[str, str] = {}
    for name in _SAFE_HEADERS:
        v = headers.get(name) if headers is not None else None
        if v:
            out[name] = str(v)[:200]
    if token_state is not None:
        out["asaas-access-token"] = token_state
    return out


class TransmissionRecorder:
    def __init__(self, db: Any) -> None:
        self._db = db
        self._lock = threading.Lock()
        self._count = 0

    def record(
        self,
        direction: str,
        method: str,
        path: str,
        status_code: int,
        outcome: str,
        *,
        event_type: str = "",
        event_id: str = "",
        ip: str = "",
        duration_ms: int = 0,
        detail: str = "",
        request_headers: Optional[dict[str, str]] = None,
        request_body: Any = None,
        response_body: Any = None,
        steps: Optional[list[dict[str, Any]]] = None,
    ) -> int:
        try:
            tid = self._db.add_billing_transmission(
                {
                    "direction": direction, "method": method, "path": path, "status_code": status_code,
                    "outcome": outcome, "event_type": event_type, "event_id": event_id, "ip": ip,
                    "duration_ms": duration_ms, "detail": detail,
                    "request_headers": json.dumps(request_headers or {}, ensure_ascii=False),
                    "request_body": dump(request_body), "response_body": dump(response_body),
                    "steps": json.dumps(steps or [], ensure_ascii=False),
                }
            )
            with self._lock:
                self._count += 1
                due = self._count % PRUNE_EVERY == 0
            if due:
                self._db.prune_billing_transmissions(KEEP_ROWS)
            return tid
        except Exception:
            return 0  # o registro é auxiliar: nunca derruba o webhook nem a cobrança


def parse_row(row: dict[str, Any]) -> dict[str, Any]:
    """Linha do banco → resposta da API (cabeçalhos e passos viram objetos)."""
    out = dict(row)
    for key, default in (("request_headers", {}), ("steps", [])):
        raw = out.get(key)
        if isinstance(raw, str):
            try:
                out[key] = json.loads(raw)
            except ValueError:
                out[key] = default
        elif raw is None:
            out[key] = default
    return out
