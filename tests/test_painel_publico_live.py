# -*- coding: utf-8 -*-
"""Painel público (walls.css-pro.com.br): etapa1 ao vivo a cada ~1 s, 304 sem mudança e resiliência a queda do backend."""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import scripts.painel_publico as P

URL = "/api/compass/etapa1?lite=1"


@pytest.fixture()
def ambiente(monkeypatch):
    estado = {"versao": 1, "chamadas": 0}

    class Backend(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            estado["chamadas"] += 1
            tag = f'"v{estado["versao"]}"'
            if self.headers.get("If-None-Match") == tag:
                self.send_response(304)
                self.end_headers()
                return
            corpo = json.dumps({"ok": True, "v": estado["versao"], "caminho_b": {"x": 1}, "portfolio_4_sistematicas": {}, "enche": "a" * 900}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("ETag", tag)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

    back = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    front = P.PainelServer(("127.0.0.1", 0), P.H)
    for s in (back, front):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(P, "BACKEND", f"http://127.0.0.1:{back.server_port}")
    monkeypatch.setattr(P, "LIVE_TTL", 0.0)
    for d in (P._cache, P._locks, P._live_fail, P._live_tag):
        d.clear()
    estado["base"] = f"http://127.0.0.1:{front.server_port}"
    yield estado
    front.shutdown()
    back.shutdown()
    for d in (P._cache, P._locks, P._live_fail, P._live_tag):
        d.clear()


def _get(base, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(base + URL, headers=headers or {}), timeout=10) as r:
            return r.status, r.headers.get("ETag"), json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None, None


def test_versao_nova_chega_no_pedido_seguinte_e_sem_campos_internos(ambiente):
    _, tag1, j1 = _get(ambiente["base"])
    ambiente["versao"] = 2
    _, tag2, j2 = _get(ambiente["base"])
    assert (j1["v"], j2["v"]) == (1, 2) and tag1 != tag2
    assert "caminho_b" not in j2 and "portfolio_4_sistematicas" not in j2


def test_sem_mudanca_responde_304_inclusive_com_etag_fraco(ambiente):
    _, tag, _ = _get(ambiente["base"])
    assert _get(ambiente["base"], {"If-None-Match": tag})[0] == 304
    assert _get(ambiente["base"], {"If-None-Match": "W/" + tag})[0] == 304


def test_backend_fora_entrega_ultima_versao_boa(ambiente, monkeypatch):
    _get(ambiente["base"])
    monkeypatch.setattr(P, "BACKEND", "http://127.0.0.1:1")
    status, _, j = _get(ambiente["base"])
    assert status == 200 and j["v"] == 1