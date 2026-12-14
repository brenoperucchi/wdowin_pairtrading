"""Regras de saída do executor pareado para as entradas do card (02/12/2026).

P (publicada) do card: stop do card, sem alvo, fica até o sinal oposto do card ou 17:25. A a D: 12 barras. E: 24 barras.
O MetaTrader5 só existe no Python do Wine, então o módulo é substituído por um stub.
"""
import datetime as dt
import importlib.util
import os
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_executor(outdir):
    stub = types.ModuleType("MetaTrader5")
    sys.modules["MetaTrader5"] = stub
    spec = importlib.util.spec_from_file_location("esp_paired_executor_t", os.path.join(ROOT, "scripts", "esp_paired_executor.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.OUTDIR = outdir
    return mod


class DueRules(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(dir=os.path.expanduser("~/.cache"))
        self.m = load_executor(self._tmp.name)
        self.ex = self.m.Exec("WINZ26", False)
        self.t0 = dt.datetime(2026, 12, 2, 10, 25)          # hora em que o sinal ficou conhecido

    def tearDown(self):
        self._tmp.cleanup()

    def due(self, leg, now, strat="CARD", sid="S"):
        return self.ex.due(self.t0, now, None, self.m.LEGS[leg], sid, strat)

    def test_perna_publicada_do_card_so_sai_no_sinal_oposto(self):
        self.assertIsNone(self.due("P", self.t0 + dt.timedelta(hours=3)))       # não vale a regra de 12 barras
        self.ex.end_at["S"] = dt.datetime(2026, 12, 2, 14, 5)
        self.assertIsNone(self.due("P", dt.datetime(2026, 12, 2, 14, 4, 59)))
        self.assertEqual(self.due("P", dt.datetime(2026, 12, 2, 14, 5)), "sinal oposto")

    def test_pernas_a_a_d_saem_em_12_barras_e_a_e_em_24(self):
        self.assertIsNone(self.due("A", self.t0 + dt.timedelta(minutes=59)))
        self.assertEqual(self.due("A", self.t0 + dt.timedelta(minutes=60)), "12 barras")
        self.assertIsNone(self.due("E", self.t0 + dt.timedelta(minutes=119)))
        self.assertEqual(self.due("E", self.t0 + dt.timedelta(minutes=120)), "24 barras")

    def test_17_25_fecha_tudo(self):
        for leg in self.m.LEGS:
            self.assertEqual(self.due(leg, dt.datetime(2026, 12, 2, 17, 25)), "17:25")

    def test_perna_e_tem_alvo_e_stop_proprios(self):
        e = self.m.LEGS["E"]
        self.assertEqual((e["sl"], e["tp"], e["magic"]), (280.0, 240.0, 72105))


if __name__ == "__main__":
    unittest.main()
