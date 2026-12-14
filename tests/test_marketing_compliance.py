# -*- coding: utf-8 -*-
"""Portão de conformidade das legendas: o que o Brand Bible proíbe é barrado; o resumo normal do pregão passa."""

import unittest

from cloud_saas.marketing.compliance import check_caption, describe

# Legenda real do resumo do pregão (sai do painel): fala COMPRA/VENDA como direção do sinal, com os avisos fixos.
REAL = (
    "Pregão de 25/11 · WDO\n#1 09:35 COMPRA → STOP -3,0 pts\n#2 10:10 VENDA → maior movimento a favor +6,5 pts\n"
    "2 sinais: 1 stop e 1 sem stop.\n\nEste resumo mostra as entradas sinalizadas pelas Walls, não o resultado de uma conta ou de um robô. "
    "É um indicador de apoio ao trader.\n\nConteúdo educacional. Sem recomendação de investimento. Resultado passado não garante resultado futuro.\n#MagicWalls #WDO #B3"
)


class ComplianceTests(unittest.TestCase):
    def codes(self, text):
        return {v.code for v in check_caption(text)}

    def test_real_end_of_day_caption_passes(self):
        self.assertEqual(check_caption(REAL), [])

    def test_order_to_trade_is_blocked_but_direction_nouns_are_not(self):
        for bad in ("Compre agora", "COMPRE na Wall", "Venda agora o mini", "Call ao vivo hoje"):
            self.assertIn("ORDER_TO_TRADE", self.codes(bad), bad)
        self.assertEqual(self.codes("Sinal de compra às 09:35 e de venda às 10:10"), set())

    def test_guaranteed_result_and_profit_promises(self):
        for bad in ("Lucro garantido", "Assertividade garantida", "Resultado garantido", "Sem risco", "Ganhe R$ 300 por dia", "Fature com o mini",
                    "Renda extra todo mês", "Dinheiro fácil", "5% ao dia"):
            self.assertTrue(self.codes(bad), bad)

    def test_consistency_and_signal_room(self):
        self.assertIn("CONSISTENCY_PROMISE", self.codes("Vire consistente em 7 dias"))
        self.assertIn("CONSISTENCY_PROMISE", self.codes("Nunca mais leve stop"))
        self.assertIn("CONSISTENCY_PROMISE", self.codes("Sinal INFALÍVEL"))
        self.assertIn("SIGNAL_ROOM", self.codes("Entre na nossa sala de sinais"))
        self.assertIn("SIGNAL_ROOM", self.codes("Siga nossas entradas"))

    def test_the_mandatory_disclaimer_is_not_flagged(self):
        self.assertEqual(check_caption("Resultado passado não garante resultado futuro. Sem recomendação de investimento."), [])

    def test_accents_and_case_do_not_hide_a_violation(self):
        self.assertTrue(check_caption("LUCRO GARANTIDO"))
        self.assertTrue(check_caption("lucro garantído"))

    def test_describe_lists_the_matches(self):
        text = describe(check_caption("Compre agora com lucro garantido"))
        self.assertIn("compre", text)
        self.assertIn("garantido", text)


if __name__ == "__main__":
    unittest.main()
