"""Conta demo 72033102 segue o motor único (18/12/2026).

Antes, o feed da conta (scripts/card_signal_feed.mjs) calculava as entradas com a regra antiga do card e o executor
inventava as saídas (6 pernas, BE, 12 barras), então a conta operava coisa diferente do gráfico. Agora:
  - o feed só traduz o registro de core/div_ops_ledger.py (o mesmo que o gráfico desenha) para o CSV;
  - o executor abre uma perna por operação (P = saída do card, E = fixa), com stop/alvo do registro, e fecha quando o
    registro encerra;
  - o contrato vem do vencimento no MT5 (o WINZ26 fixo parou a conta em 16/12/2026).
O MetaTrader5 só existe no Python do Wine, então o módulo é substituído por um stub.
"""
import datetime as dt
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import ops_ledger_feed as feed  # noqa: E402
from core.div_ops_ledger import replay_view  # noqa: E402


def load_executor(outdir):
    sys.modules["MetaTrader5"] = types.ModuleType("MetaTrader5")
    spec = importlib.util.spec_from_file_location("esp_paired_executor_t", os.path.join(ROOT, "scripts", "esp_paired_executor.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.OUTDIR = outdir
    return mod


def ledger_16_12():
    fx = json.load(open(os.path.join(ROOT, "tests", "fixtures", "div_ops_win_2026-12-16.json"), encoding="utf-8"))
    view = replay_view("2026-12-16", fx["bars"], fx["walls"], asset="WIN")
    # o feed lê o arquivo gravado pelo publicador (chave "modes"); replay_view devolve a mesma coisa em "exits"
    return {"date": view["date"], "modes": view["exits"]}


class Feed(unittest.TestCase):
    def test_linhas_sao_as_operacoes_do_registro_nas_duas_saidas(self):
        rows = [r.split(",") for r in feed.ledger_rows(ledger_16_12())]
        hdr = feed.CSV_HEADER.split(",")
        got = [dict(zip(hdr, r)) for r in rows]
        card = [(g["direction"], g["known_time"], g["end_known"], g["exit_reason"]) for g in got if g["strategy"] == "CARD_OP"]
        fixa = [(g["direction"], g["known_time"], g["end_known"], g["exit_reason"], g["tp_price"] != "") for g in got if g["strategy"] == "FIXA"]
        self.assertEqual(card, [("VENDA", "10:15", "14:45", "oposto"), ("COMPRA", "15:10", "16:00", "oposto"), ("VENDA", "16:05", "17:00", "stop")])
        self.assertEqual(fixa, [("VENDA", "10:15", "10:15", "alvo", True), ("COMPRA", "14:45", "14:50", "stop", True),
                                ("COMPRA", "15:10", "15:45", "alvo", True), ("VENDA", "16:05", "16:30", "alvo", True)])
        self.assertEqual(len({g["id"] for g in got}), len(got))
        self.assertTrue(all(g["stop_price"] for g in got))

    def test_operacao_reconstruida_nao_vai_para_a_conta(self):
        led = ledger_16_12()
        for op in led["modes"]["card_op"]["ops"]:
            op["catchup"] = True
        rows = feed.ledger_rows(led)
        self.assertFalse([r for r in rows if ",CARD_OP," in r])
        self.assertEqual(len(rows), 4)

    def test_operacao_aberta_sai_sem_end_known(self):
        led = ledger_16_12()
        op = led["modes"]["fixo"]["ops"][-1]
        op["status"] = "EM_OPERACAO"
        row = dict(zip(feed.CSV_HEADER.split(","), feed.ledger_rows(led)[-1].split(",")))
        self.assertEqual((row["known_time"], row["end_known"], row["exit_reason"]), ("16:05", "", ""))


class Executor(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(dir=os.path.expanduser("~/.cache"))
        self.m = load_executor(self._tmp.name)
        self.ex = self.m.Exec("WING27", False)

    def tearDown(self):
        self._tmp.cleanup()

    def test_contrato_pelo_vencimento_no_mt5(self):
        ts = lambda y, mo, d: dt.datetime(y, mo, d, 18, tzinfo=dt.timezone.utc).timestamp()  # noqa: E731
        syms = [SimpleNamespace(name="WINZ26", expiration_time=ts(2026, 12, 16)),
                SimpleNamespace(name="WING27", expiration_time=ts(2027, 2, 17)),
                SimpleNamespace(name="WINJ27", expiration_time=ts(2027, 4, 14)),
                SimpleNamespace(name="WIN$N", expiration_time=0), SimpleNamespace(name="WINZ26_X", expiration_time=ts(2026, 12, 20))]
        self.assertEqual(self.m.pick_win_symbol(syms, dt.date(2026, 12, 15)), "WINZ26")
        self.assertEqual(self.m.pick_win_symbol(syms, dt.date(2026, 12, 16)), "WING27")   # dia do vencimento já rola
        self.assertEqual(self.m.pick_win_symbol(syms, dt.date(2026, 12, 18)), "WING27")
        self.assertEqual(self.m.pick_win_symbol([], dt.date(2026, 12, 18)), "")

    def test_uma_perna_por_saida_do_grafico(self):
        self.assertEqual(self.m.STRATEGY_LEG, {"CARD_OP": "P", "FIXA": "E"})
        self.assertEqual({k: v["magic"] for k, v in self.m.LEGS.items()}, {"P": 72100, "E": 72105})

    def test_fecha_quando_o_registro_encerra_e_na_rede_de_seguranca(self):
        self.assertIsNone(self.ex.due(dt.datetime(2026, 12, 18, 15, 0), "S"))
        self.ex.end_at["S"], self.ex.end_why["S"] = dt.datetime(2026, 12, 18, 14, 45), "oposto"
        self.assertIsNone(self.ex.due(dt.datetime(2026, 12, 18, 14, 44, 59), "S"))
        self.assertEqual(self.ex.due(dt.datetime(2026, 12, 18, 14, 45), "S"), "registro:oposto")
        self.assertEqual(self.ex.due(dt.datetime(2026, 12, 18, 17, 58), "X"), "17:58")

    def test_nao_abre_com_preco_alem_do_stop(self):
        self.assertTrue(self.m.stop_ok(1, 168000, 167800))
        self.assertFalse(self.m.stop_ok(1, 167790, 167800))
        self.assertTrue(self.m.stop_ok(-1, 168000, 168200))
        self.assertFalse(self.m.stop_ok(-1, 168210, 168200))


if __name__ == "__main__":
    unittest.main()
