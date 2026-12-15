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

    # ── Textos editáveis (tela Marketing > Textos da legenda) ───────────────────────────────

    URL = "/api/v1/admin/marketing/caption-texts"

    def test_textos_sem_login_admin_recusam(self):
        self.assertIn(self.client.get(self.URL).status_code, (401, 403))
        pro = self._login("pro2@test.local", "pro")
        self.assertEqual(self.client.get(self.URL, headers=pro).status_code, 403)
        self.assertEqual(self.client.put(self.URL, json={}, headers=pro).status_code, 403)

    def test_textos_padrao_e_salvar_so_guarda_o_que_difere(self):
        r = self.client.get(self.URL, headers=self.hdr).json()
        self.assertEqual(r["notices"], r["notice_defaults"])
        self.assertEqual(r["tones"], r["tone_defaults"])
        novo = "Aviso novo do resumo."
        r = self.client.put(self.URL, json={"notices": {"result_notice": novo}}, headers=self.hdr)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["notices"]["result_notice"], novo)
        self.assertEqual(r.json()["notices"]["past_notice"], r.json()["notice_defaults"]["past_notice"])
        self.assertEqual(self.client.get(self.URL, headers=self.hdr).json()["notices"]["result_notice"], novo)
        # voltar ao padrão apaga o registro
        padrao = r.json()["notice_defaults"]["result_notice"]
        self.client.put(self.URL, json={"notices": {"result_notice": padrao}}, headers=self.hdr)
        self.assertNotIn("caption_texts_json", self.app.state.db.get_billing_settings())

    def test_textos_invalidos_sao_recusados(self):
        casos = [
            {"notices": {"disclaimer": "Aviso sem a frase exigida."}},
            {"notices": {"past_notice": ""}},
            {"notices": {"past_notice": "duas\nlinhas"}},
            {"notices": {"inventado": "x"}},
            {"tones": {"sobrio": {"style": "", "temperature": 0.3}}},
            {"tones": {"sobrio": {"style": "ok", "temperature": 3}}},
            {"tones": {"gritando": {"style": "ok", "temperature": 0.3}}},
        ]
        for body in casos:
            r = self.client.put(self.URL, json=body, headers=self.hdr)
            self.assertEqual(r.status_code, 422, body)
            self.assertEqual(r.json()["code"], "CAPTION_TEXTS_INVALID")

    def test_aviso_educacional_pode_ter_mais_texto_desde_que_mantenha_a_frase_exigida(self):
        ok = "Conteúdo educacional. Sem recomendação de investimento. Estudo quantitativo."
        self.assertEqual(self.client.put(self.URL, json={"notices": {"disclaimer": ok}}, headers=self.hdr).status_code, 200)

    def test_estilo_salvo_vai_no_prompt_e_a_temperatura_na_chamada(self):
        estilo = "tom bem humorado e curto, sem exagero"
        r = self.client.put(self.URL, json={"tones": {"chamativo": {"style": estilo, "temperature": 0.11}}}, headers=self.hdr)
        self.assertEqual(r.status_code, 200, r.text)
        with mock.patch.dict(os.environ, {"MW_GATEWAY_URL": self.gw.url, "MW_GATEWAY_KEY": "k"}):
            self.assertEqual(self._post(tone="chamativo").status_code, 200)
            self.assertEqual(self._post(tone="sobrio").status_code, 200)
        cham, sob = self.gw.requests
        self.assertIn(estilo, cham["body"]["messages"][0]["content"])
        self.assertEqual(cham["body"]["temperature"], 0.11)
        self.assertNotIn(estilo, sob["body"]["messages"][0]["content"])

    def test_restaurar_padrao(self):
        self.client.put(self.URL, json={"notices": {"past_notice": "Outro aviso."}}, headers=self.hdr)
        r = self.client.delete(self.URL, headers=self.hdr)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["notices"], r.json()["notice_defaults"])


class InstagramSettingsTests(MarketingBase):
    URL = "/api/v1/admin/marketing/instagram"
    TOKEN = "EAAtesteDoTokenInstagram" + "x" * 30 + "FIM1"

    def test_sem_login_admin_recusa(self):
        self.assertIn(self.client.get(self.URL).status_code, (401, 403))
        pro = self._login("pro3@test.local", "pro")
        self.assertEqual(self.client.get(self.URL, headers=pro).status_code, 403)
        self.assertEqual(self.client.put(self.URL, json={"token": self.TOKEN}, headers=pro).status_code, 403)

    def test_salva_cifrado_nunca_devolve_o_token_e_o_canal_passa_a_usar(self):
        antes = self.client.get(self.URL, headers=self.hdr).json()
        self.assertFalse(antes["token"]["configured"])
        r = self.client.put(self.URL, json={"token": self.TOKEN, "user_id": "17841422373577562"}, headers=self.hdr)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["token"]["configured"])
        self.assertEqual(data["token"]["source"], "painel")
        self.assertEqual(data["token"]["last4"], "FIM1")
        self.assertEqual(data["user_id"]["value"], "17841422373577562")
        self.assertNotIn(self.TOKEN, r.text)
        self.assertNotIn(self.TOKEN, self.client.get(self.URL, headers=self.hdr).text)
        # no banco fica cifrado
        stored = self.app.state.db.get_billing_settings()["meta_ig_token"]
        self.assertTrue(stored["is_secret"])
        self.assertNotIn(self.TOKEN, stored["value"])
        # o canal do Instagram passa a estar configurado
        st = self.client.get("/api/v1/admin/marketing/status", headers=self.hdr).json()
        self.assertTrue(st["channels"]["instagram"]["configured"])
        # o evento de auditoria não leva o valor
        ev = str(self.client.get("/api/v1/admin/marketing/posts", headers=self.hdr).json())
        self.assertNotIn(self.TOKEN, ev)

    def test_valores_invalidos_sao_recusados(self):
        for body in ({"token": "curto"}, {"token": "a b " + "x" * 50}, {"user_id": "abc"}, {}):
            r = self.client.put(self.URL, json=body, headers=self.hdr)
            self.assertEqual(r.status_code, 422, body)

    def test_remover_volta_ao_ambiente(self):
        self.client.put(self.URL, json={"token": self.TOKEN}, headers=self.hdr)
        r = self.client.delete(self.URL + "/token", headers=self.hdr)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["token"]["configured"])
        self.assertEqual(self.client.delete(self.URL + "/outro", headers=self.hdr).status_code, 404)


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
