"""Rota do servidor de legendas com IA (/api/v1/admin/marketing/caption), com um gateway falso."""

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from fastapi.testclient import TestClient

from tests.test_marketing import MarketingBase

ORIGINAL = "Magic Walls · Resumo do pregão WIN\n\n• #1 · 11:35 · Venda (175.105) → +1.325 pts\n\nTotal: 1 sinal."
HOOK = "Uma pernada de +1.325 pts no WIN."
CLOSING = "Estudo educacional, sem promessa de resultado."


class _Gateway:
    def __init__(self):
        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                return

            def do_POST(self):
                size = int(self.headers.get("Content-Length") or 0)
                outer.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": json.loads(self.rfile.read(size))})
                data = json.dumps({"result": {"gancho": HOOK, "fechamento": CLOSING}, "model_resolved": "strata-fake", "latency_ms": 5}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


class CaptionRouteTests(MarketingBase):
    def setUp(self):
        super().setUp()
        self.gw = _Gateway()
        self.addCleanup(self.gw.server.shutdown)

    def _post(self, **extra):
        body = {"body": ORIGINAL, "asset": "WIN", "tone": "equilibrado", **extra}
        return self.client.post("/api/v1/admin/marketing/caption", json=body, headers=self.hdr)

    def test_sem_login_admin_recusa(self):
        r = self.client.post("/api/v1/admin/marketing/caption", json={"body": ORIGINAL, "asset": "WIN"})
        self.assertIn(r.status_code, (401, 403))
        pro = self._login("pro@test.local", "pro")
        r = self.client.post("/api/v1/admin/marketing/caption", json={"body": ORIGINAL, "asset": "WIN"}, headers=pro)
        self.assertEqual(r.status_code, 403)

    def test_sem_chave_no_servidor_devolve_503_sem_vazar_caminho(self):
        with mock.patch.dict(os.environ, {"MW_GATEWAY_URL": self.gw.url, "MW_GATEWAY_KEY": "", "MW_GATEWAY_KEY_FILE": ""}):
            r = self._post()
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["code"], "CAPTION_NO_KEY")
        self.assertEqual(self.gw.requests, [])

    def test_gera_variante_com_chave_do_ambiente_e_usa_o_projeto_do_ks4(self):
        with mock.patch.dict(os.environ, {"MW_GATEWAY_URL": self.gw.url, "MW_GATEWAY_KEY": "chave-de-teste"}):
            r = self._post()
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["variant_b"], f"{HOOK}\n\n{ORIGINAL.strip()}\n\n{CLOSING}")
        req = self.gw.requests[0]
        self.assertEqual(req["path"], "/v1/structured/local")
        self.assertEqual(req["auth"], "Bearer chave-de-teste")
        self.assertEqual(req["body"]["project"], "magicwalls-ks4")
        self.assertNotIn("chave-de-teste", r.text)

    def test_chave_pelo_arquivo_e_validacao_de_entrada(self):
        key = os.path.join(self._tmp.name, "k.json")
        with open(key, "w") as f:
            json.dump({"api_key": "da-pasta"}, f)
        with mock.patch.dict(os.environ, {"MW_GATEWAY_URL": self.gw.url, "MW_GATEWAY_KEY": "", "MW_GATEWAY_KEY_FILE": key}):
            self.assertEqual(self._post().status_code, 200)
            self.assertEqual(self.gw.requests[0]["auth"], "Bearer da-pasta")
            self.assertEqual(self._post(asset="win x").status_code, 422)
            self.assertEqual(self._post(tone="gritando").status_code, 422)
            self.assertEqual(self._post(body="").status_code, 422)


if __name__ == "__main__":
    unittest.main()


class PinnedAddrTests(unittest.TestCase):
    def test_conecta_no_ip_fixo_mantendo_o_nome_da_url(self):
        import socket

        from cloud_saas import captions

        seen = {}

        def fake_create(address, *a, **k):
            seen["address"] = address
            raise OSError("parou aqui de propósito")

        cfg = captions.GatewayConfig(url="https://nome-que-nao-resolve.ts.net:8444", key_file=None, project="p", key="k", addr="100.77.217.53", timeout=2)
        with mock.patch.object(socket, "create_connection", fake_create):
            with self.assertRaises(captions.BridgeError) as ctx:
                captions.call_gateway(cfg, "k", "legenda 1", "WIN", None, "equilibrado")
        self.assertEqual(seen["address"], ("100.77.217.53", 8444))
        self.assertEqual(ctx.exception.code, "GATEWAY_DOWN")
