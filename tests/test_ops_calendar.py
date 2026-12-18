# -*- coding: utf-8 -*-
"""Calendário das operações do motor único (pedido do Breno, 18/12/2026).

O calendário de baixo do gráfico ficava vazio: dependia de um backtest antigo (portfolio_4_sistematicas) que não existe
no servidor. Agora o publicador resume os arquivos do registro (core/div_ops_ledger.py) e a API serve em
/api/compass/operacoes/calendario. Os registros de dias sem arquivo vêm de scripts/ops_ledger_backfill.py, com a mesma
reconstrução que o gráfico usa (replay_view).
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from cloud_saas.app import create_app
from core.div_ops_ledger import VERSION, new_state, replay_view
from scripts.cloud_publisher import ops_calendar_from_dir
from scripts.ops_ledger_backfill import rebuild_state
from tests.test_cloud_saas import _make_settings, _signed_push_request


def _state(day: str, asset: str, ops: dict) -> dict:
    st = new_state(day, asset)
    st["source"] = "reconstruido"
    for mode, lst in ops.items():
        st["modes"][mode]["ops"] = lst
    return st


OP = {"label": "V1", "side": -1, "entry_idx": 32, "entry_time": "11:40", "entry_price": 166810.0, "exit_idx": 34,
      "exit_time": "11:50", "exit_price": 166655.0, "pts": 155.0, "status": "ENCERRADA", "exit_reason": "oposto",
      "pivot_price": 167425.0, "stop_price": 167440.0}


class OpsCalendarFromDirTest(unittest.TestCase):
    def test_resume_os_registros_desde_a_data_de_inicio(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            for name, st in (("WIN_2026-12-18.json", _state("2026-12-18", "WIN", {"card_op": [OP], "fixo": []})),
                             ("WDO_2026-12-18.json", _state("2026-12-18", "WDO", {"card_op": []})),
                             ("WIN_2026-11-10.json", _state("2026-11-10", "WIN", {"card_op": [OP]}))):
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    json.dump(st, f)
            old = _state("2026-12-17", "WIN", {"card_op": [OP]})
            old["version"] = VERSION + 99  # versão de registro que o motor não lê mais
            with open(os.path.join(d, "WIN_2026-12-17.json"), "w", encoding="utf-8") as f:
                json.dump(old, f)
            with open(os.path.join(d, ".tmp_x.json"), "w", encoding="utf-8") as f:
                f.write("{")
            cal = ops_calendar_from_dir(d, start="2026-12-01")
        self.assertTrue(cal["ok"])
        self.assertEqual([x["date"] for x in cal["days"]], ["2026-12-18"])
        win = cal["days"][0]["WIN"]
        self.assertEqual(win["source"], "reconstruido")
        self.assertEqual(win["exits"]["card_op"][0]["pts"], 155.0)
        self.assertNotIn("entry_idx", win["exits"]["card_op"][0])  # sem estado interno
        self.assertNotIn("pivot_price", win["exits"]["card_op"][0])
        self.assertEqual(cal["days"][0]["WDO"]["exits"], {"card_op": []})


class BackfillIgualAoGraficoTest(unittest.TestCase):
    def test_registro_reconstruido_igual_a_replay_view(self) -> None:
        from core.div_engines_view import detect
        path = os.path.join(os.path.dirname(__file__), "..", "research", "baselines", "motor_unico_2026-12", "entradas",
                            "2026-12-01.json")
        if not os.path.exists(path):
            self.skipTest("baseline de dezembro ausente")
        with open(path, encoding="utf-8") as f:
            win = json.load(f)["WIN"]
        st = rebuild_state("2026-12-01", win["bars"], win["walls"], "WIN", detect)
        view = replay_view("2026-12-01", win["bars"], win["walls"], "WIN", detect=detect)
        for mode, ex in view["exits"].items():
            got = [(o["label"], o["entry_time"], o.get("exit_time"), o.get("pts")) for o in st["modes"][mode]["ops"]]
            want = [(o["label"], o["entry_time"], o.get("exit_time"), o.get("pts")) for o in ex["ops"]]
            self.assertEqual(got, want, mode)
        self.assertEqual(st["source"], "reconstruido")


class OpsCalendarRouteTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.settings = _make_settings(os.path.join(self._tmp.name, "t.db"))
        self.app = create_app(self.settings)
        self.client = TestClient(self.app)
        body = {"email": "core_cal@mw.com", "password": "StrongPassword!123", "full_name": "T", "plan": "core",
                "status": "active", "days": 30, "terms_version": self.settings.terms_version}
        r = self.client.post("/api/v1/admin/users", json=body, headers={"X-Admin-Key": self.settings.admin_api_key})
        self.assertEqual(r.status_code, 200, r.text)
        tok = self.client.post("/auth/login", json={"email": "core_cal@mw.com", "password": "StrongPassword!123",
                                                    "device_fp": "fp-c"}).json()["access_token"]
        self.h = {"Authorization": f"Bearer {tok}"}

    def tearDown(self) -> None:
        self.app.state.db.close()
        self._tmp.cleanup()

    def test_serve_o_calendario_publicado(self) -> None:
        self.assertEqual(self.client.get("/api/compass/operacoes/calendario", headers=self.h).status_code, 503)
        cal = {"ok": True, "start": "2026-12-01", "days": [{"date": "2026-12-18", "WIN": {"source": "ao_vivo",
                                                                                          "exits": {"card_op": []}}}]}
        payload = {"producer_id": "vps-01", "producer_role": "primary",
                   "snapshots": {"core": {"ops_calendar": cal}, "pro": {"ops_calendar": cal}}}
        self.assertEqual(_signed_push_request(self.client, self.settings.push_hmac_secret, payload).status_code, 200)
        r = self.client.get("/api/compass/operacoes/calendario", headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["days"][0]["date"], "2026-12-18")
        self.assertEqual(self.client.get("/api/compass/operacoes/calendario").status_code, 401)


if __name__ == "__main__":
    unittest.main()


def test_calendar_marks_open_op_with_last_price():
    """18/12/2026: a C2 aberta entrava no calendário valendo zero; agora leva o último preço visto do pregão."""
    from scripts.cloud_publisher import ops_calendar_with_last

    cal = {"ok": True, "start": "2026-12-01", "days": [
        {"date": "2026-12-17", "WIN": {"exits": {"card_op": [{"label": "V1", "status": "ENCERRADA", "pts": 10}]}}},
        {"date": "2026-12-18", "WIN": {"exits": {"card_op": [{"label": "C2", "status": "EM_OPERACAO", "entry_price": 166830}]}}},
    ]}
    last = {("WIN", "2026-12-18"): {"close": 168000.0, "time": "17:45"}, ("WIN", "2026-12-17"): {"close": 1.0, "time": "17:55"}}
    out = ops_calendar_with_last(cal, last)
    assert out["days"][1]["WIN"]["last_close"] == 168000.0
    assert out["days"][1]["WIN"]["last_time"] == "17:45"
    assert "last_close" not in out["days"][0]["WIN"]  # dia sem aberta fica igual
    assert "last_close" not in cal["days"][1]["WIN"]  # não mexe no cache
    assert ops_calendar_with_last(None, last) is None
