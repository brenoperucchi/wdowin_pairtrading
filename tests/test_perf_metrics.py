# -*- coding: utf-8 -*-
"""Admin > Velocidade: validação do que o navegador envia, agregação por pessoa/aparelho e leitura de onde está a demora."""

from __future__ import annotations

from dataclasses import replace
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from cloud_saas.app import create_app
from cloud_saas import perf
from tests.test_cloud_saas import _make_settings

ADMIN = {"X-Admin-Key": "test-admin-api-key"}


def st(n=10, p50=100, p95=200, mx=300, kb=1.0, err=0):
    return {"n": n, "p50": p50, "p95": p95, "max": mx, "kb": kb, "err": err}


class PerfLogicTests(unittest.TestCase):
    def test_endpoint_name_tira_dominio_parametros_e_ids(self):
        self.assertEqual(perf.endpoint_name("https://app.x.com/api/compass/etapa1?date=2026-12-14"), "/api/compass/etapa1")
        self.assertEqual(perf.endpoint_name("/api/v1/admin/users/42/kick"), "/api/v1/admin/users/{id}/kick")

    def test_veredito_aponta_onde_esta_a_demora(self):
        slow_upd = st(n=20, p95=8000)
        self.assertEqual(perf.verdict(st(n=20, p95=3000), {}, st(n=0)), "ok")
        self.assertEqual(perf.verdict(slow_upd, {"/api/a": st(p95=2500)}, st(n=0)), "rede_api")
        self.assertEqual(perf.verdict(slow_upd, {"/api/a": st(p95=300)}, st(n=3, mx=600)), "front")
        self.assertEqual(perf.verdict(slow_upd, {"/api/a": st(p95=300)}, st(n=0)), "cadencia")
        self.assertEqual(perf.verdict(st(n=0), {}, st(n=0)), "sem_dados")

    def test_resumo_agrupa_por_pessoa_e_aparelho_e_respeita_a_janela(self):
        now = 10_000.0
        mk = lambda email, dev, ts, p95: {  # noqa: E731
            "ts": ts, "uid": 1, "email": email, "device": dev, "conn": "4g", "page": "/", "window_sec": 60, "visible_sec": 60,
            "endpoints": {"/api/compass/etapa1": st(p95=p95)}, "update": st(n=20, p50=2700, p95=3000), "longtasks": st(n=0),
        }
        rows = [mk("a@x", "Chrome/Win", now - 60, 500), mk("a@x", "Chrome/Win", now - 120, 900),
                mk("b@x", "Safari/iOS", now - 30, 100), mk("velho@x", "Chrome/Win", now - 99_999, 100)]
        out = perf.summarize(rows, minutes=30, now=now)
        self.assertEqual(out["sample_count"], 3)
        self.assertEqual([g["email"] for g in out["groups"]], ["b@x", "a@x"])  # mais recente primeiro
        a = out["groups"][1]
        self.assertEqual(a["samples"], 2)
        self.assertEqual(a["endpoints"]["/api/compass/etapa1"]["p95"], 900)  # pior p95, conservador
        self.assertEqual(a["update"]["n"], 40)


class PerfApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.app = create_app(replace(_make_settings(os.path.join(self._tmp.name, "t.db")), asaas_api_key="$aact_hmlg_x"))
        self.client = TestClient(self.app)

    def tearDown(self):
        self.app.state.db.close()
        self._tmp.cleanup()

    def test_envio_exige_login(self):
        r = self.client.post("/api/v1/perf/sample", json={"page": "/"})
        self.assertEqual(r.status_code, 401)

    def test_leitura_exige_admin(self):
        self.assertEqual(self.client.get("/api/v1/admin/perf").status_code, 401)
        r = self.client.get("/api/v1/admin/perf", headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["groups"], [])

    def test_rotulo_do_aparelho_mantem_o_ponto_medio_e_tira_marcacao(self):
        body = perf.PerfSample.model_validate({"device": "Chrome · Linux <script>", "conn": "4g · rtt 100 ms"})
        sample = perf.clean_sample(body, user={"id": 1, "email": "a@x"}, now=1.0)
        self.assertEqual(sample["device"], "Chrome · Linux script")
        self.assertEqual(sample["conn"], "4g · rtt 100 ms")

    def test_amostra_invalida_e_recusada(self):
        store = self.app.state.store if hasattr(self.app.state, "store") else None
        body = perf.PerfSample.model_validate({"endpoints": {"/api/x": {"n": 5, "p50": 10, "p95": 20, "max": 30}}})
        sample = perf.clean_sample(body, user={"id": 7, "email": "t@x"}, now=1.0)
        self.assertEqual(sample["email"], "t@x")
        with self.assertRaises(Exception):
            perf.PerfSample.model_validate({"update": {"n": 1, "p95": -5}})
        self.assertIsNotNone(store) if store else None


if __name__ == "__main__":
    unittest.main()
