#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ponte local de legendas com IA (variante B) para a tela de Marketing.

A tela envia o CORPO da legenda (sem os avisos fixos). A ponte pede ao llm-gateway (Strata, na 5090) DUAS frases:
um gancho de abertura e um fechamento. O código monta a variante B = gancho + legenda original INTACTA + fechamento,
e valida as frases. A chave do gateway fica só aqui: nunca vai para o navegador. Os avisos fixos e as hashtags são
anexados pela tela depois.

Regras que a ponte garante (a IA não decide nada disso):
  - a legenda original (números, horários, direções) nunca passa pela IA: ela só escreve as duas frases;
  - as frases não trazem número que não exista na original;
  - sem promessa de ganho, sem recomendação, sem hashtag;
  - uma chamada por vez (o Strata é compartilhado) e no máximo 2 tentativas por pedido.

Uso:  caption_bridge.py [--port 8095]
Chave: ~/.config/magicwalls-marketing/gateway-key.json (modo 600). Nada é registrado em log além de metadados.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional, Tuple

PROJECT = "magicwalls-marketing"
GATEWAY_URL = os.environ.get("MW_GATEWAY_URL", "http://127.0.0.1:8080")
KEY_FILE = pathlib.Path(os.environ.get("MW_GATEWAY_KEY_FILE", pathlib.Path.home() / ".config/magicwalls-marketing/gateway-key.json"))
ALLOWED_ORIGINS = {
    o.strip() for o in os.environ.get("MW_BRIDGE_ORIGINS", "http://127.0.0.1:8098,http://127.0.0.1:8101,https://www.magicwalls.com.br,https://app.magicwalls.com.br").split(",") if o.strip()
}
# Regras, travas e chamada ao gateway vivem em cloud_saas/captions.py (fonte única, usada também pelo servidor).
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cloud_saas import captions as _captions  # noqa: E402
from cloud_saas.captions import (  # noqa: E402,F401  (reexportados: os testes e a ponte usam estes nomes)
    ATTEMPTS, BANNED, DEFAULT_TONE, HASHTAG_RE, MAX_B, MAX_BODY_IN, MAX_CLOSING, MAX_HOOK, NUM_RE, SCHEMA, TONES,
    BridgeError, assemble, facts, system_prompt, validate_phrases, validate_variant,
)


def _cfg() -> "_captions.GatewayConfig":
    return _captions.GatewayConfig(url=GATEWAY_URL, key_file=KEY_FILE, project=PROJECT)


def load_key() -> str:
    return _captions.load_key(_cfg())


def suggest(original: str, asset: str, tone: str = DEFAULT_TONE) -> Dict:
    return _captions.suggest(_cfg(), original, asset, tone)


class Handler(BaseHTTPRequestHandler):
    server_version = "caption-bridge/1"

    def log_message(self, *args):  # nunca registrar corpo nem cabeçalhos
        return

    def _cors(self) -> bool:
        origin = self.headers.get("Origin", "")
        if origin and origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            return True
        return False

    def _send(self, status: int, obj: Dict):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self._cors()
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        allowed = (self.headers.get("Origin", "") in ALLOWED_ORIGINS) and bool(self.headers.get("Origin"))
        self.send_response(204 if allowed else 403)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path != "/health":
            return self._send(404, {"ok": False})
        try:
            load_key()
            self._send(200, {"ok": True, "key": True})
        except BridgeError as exc:
            self._send(200, {"ok": False, "key": False, "detail": exc.detail})

    def do_POST(self):
        if self.path != "/suggest":
            return self._send(404, {"ok": False})
        origin = self.headers.get("Origin", "")
        if origin and origin not in ALLOWED_ORIGINS:
            return self._send(403, {"ok": False, "code": "ORIGIN", "detail": "origem não permitida"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > 16384:
                raise BridgeError(413, "BODY", "corpo grande demais")
            body = json.loads(self.rfile.read(size) or b"{}")
            result = suggest(str(body.get("body") or ""), str(body.get("asset") or ""), str(body.get("tone") or DEFAULT_TONE))
            self._send(200, result)
        except BridgeError as exc:
            self._send(exc.status, {"ok": False, "code": exc.code, "detail": exc.detail})
        except ValueError:
            self._send(400, {"ok": False, "code": "JSON", "detail": "JSON inválido"})


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8095)
    args = ap.parse_args(argv)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"ponte de legendas em http://127.0.0.1:{args.port} (gateway {GATEWAY_URL})", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
