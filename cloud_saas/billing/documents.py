# -*- coding: utf-8 -*-
"""Validação de CPF e CNPJ. O documento só é repassado à Asaas; nunca é gravado por nós."""

from __future__ import annotations

import re
from typing import Optional


def _digits(raw: str) -> str:
    return re.sub(r"\D", "", raw or "")


def _cpf_ok(d: str) -> bool:
    if len(d) != 11 or d == d[0] * 11:
        return False
    for n in (9, 10):
        s = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        if int(d[n]) != (s * 10 % 11) % 10:
            return False
    return True


def _cnpj_ok(d: str) -> bool:
    if len(d) != 14 or d == d[0] * 14:
        return False
    for n in (12, 13):
        weights = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2][-n:] if n == 12 else [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
        s = sum(int(d[i]) * weights[i] for i in range(n))
        r = s % 11
        if int(d[n]) != (0 if r < 2 else 11 - r):
            return False
    return True


def normalize_cpf_cnpj(raw: str) -> Optional[str]:
    """Devolve só os dígitos se for um CPF ou CNPJ válido; senão None."""
    d = _digits(raw)
    return d if (_cpf_ok(d) or _cnpj_ok(d)) else None
