"""Portão de conformidade das legendas (Brand Bible, seção 5: CVM 20/2021 e regras de anúncio da Meta).

Barra o que a tabela "Palavras proibidas" proíbe: ordem de compra/venda, promessa de ganho ou de resultado garantido,
promessa de consistência, "sinal infalível", dinheiro fácil e a imagem de sala de sinais. É uma rede de segurança em
código: o texto bom continua sendo responsabilidade de quem escreve e de quem aprova.

O substantivo "compra"/"venda" não é barrado: o resumo do pregão descreve a direção de cada sinal (COMPRA/VENDA) como
fato do dia. O que se barra é o imperativo ("compre", "venda agora") e a promessa.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Violation:
    code: str
    message: str
    match: str


# (código, explicação, expressão). O texto é comparado sem acento e em minúsculas.
_RULES: tuple[tuple[str, str, str], ...] = (
    ("ORDER_TO_TRADE", "ordem de compra ou venda (CVM 20: recomendação de valores mobiliários)",
     r"\bcompre\b|\bcomprem\b|\bvenda (agora|ja|aqui)\b|\bvendam\b|\bcall ao vivo\b|\bentre (agora|ja) (comprado|vendido)\b"),
    ("GUARANTEED_RESULT", "promessa de resultado garantido",
     r"\bgarantid[oa]s?\b|\bgarantimos\b|\bresultado certo\b|\bsem risco\b|\brisco zero\b|\b100% de acerto\b"),
    ("PROFIT_PROMISE", "promessa de ganho",
     r"\bganhe\b|\bfature\b|\bfaturar\b|\blucro (certo|facil|rapido)\b|\bdinheiro (facil|rapido)\b|\brenda extra\b|"
     r"\b\d+\s*%\s*ao\s*(dia|mes|semana)\b|\bpague[mi]?\b.*\bcontas\b|\bviver de trade\b"),
    ("CONSISTENCY_PROMISE", "promessa de consistência ou de fim das perdas",
     r"\bvire consistente\b|\bnunca mais (leve|perca|tome)\b|\bsem perdas\b|\bnao perde\b|\binfalivel\b"),
    ("SIGNAL_ROOM", "linguagem de sala de sinais ou de indicação de carteira",
     r"\bsala de sinais\b|\bgrupo de calls?\b|\bsiga (as )?nossas? (entradas|calls?|sinais)\b|\bcopie (as )?nossas? (entradas|operacoes)\b"),
)
_COMPILED = tuple((code, msg, re.compile(rx)) for code, msg, rx in _RULES)


def _plain(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in folded if not unicodedata.combining(ch)).lower()


def check_caption(caption: str) -> list[Violation]:
    """Lista o que viola a tabela de palavras proibidas; lista vazia = passou."""
    plain = _plain(caption)
    found: list[Violation] = []
    for code, message, rx in _COMPILED:
        m = rx.search(plain)
        if m:
            found.append(Violation(code, message, m.group(0)))
    return found


def describe(violations: list[Violation]) -> str:
    return "; ".join(f'"{v.match}" ({v.message})' for v in violations)
