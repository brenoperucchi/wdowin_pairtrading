# -*- coding: utf-8 -*-
"""Textos editáveis da legenda (tela Marketing > Textos da legenda).

Só o que é texto de estilo ou aviso fica editável: os avisos fixos e as instruções de estilo de cada tom da IA.
As travas ficam no código e não dependem do que for salvo aqui: números, termos proibidos e hashtags
(`cloud_saas/captions.py`) e a frase de "sem recomendação de investimento" que o servidor exige em toda legenda.
Guardamos só o que difere do padrão, na tabela billing_settings (chave `caption_texts_json`); apagar volta ao padrão.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional, Tuple

from cloud_saas import captions

SETTING_KEY = "caption_texts_json"
REQUIRED_PHRASE = "Conteúdo educacional. Sem recomendação de investimento."   # exigido em toda legenda (marketing/routes.py)

DEFAULT_NOTICES: Dict[str, str] = {
    "result_notice": (
        "Este resumo mostra as entradas sinalizadas pelas Walls, não o resultado de uma conta ou de um robô. "
        "Os pontos positivos são o MÁXIMO que o preço andou a favor depois do sinal. "
        "Os stops aparecem com o valor que de fato saiu. Mostramos o dia inteiro. "
        "É um indicador de apoio ao trader: o ponto de maior movimento é hipotético e não é uma saída executável."
    ),
    "disclaimer": REQUIRED_PHRASE,
    "past_notice": "Resultado passado não garante resultado futuro.",
}
NOTICE_LABELS = {
    "result_notice": "Aviso sobre o resumo",
    "disclaimer": "Aviso educacional (obrigatório)",
    "past_notice": "Aviso de resultado passado",
}
NOTICE_MAX = {"result_notice": 900, "disclaimer": 300, "past_notice": 200}
STYLE_MAX = 1800
TONE_LABELS = {"sobrio": "Sóbrio", "equilibrado": "Equilibrado", "chamativo": "Chamativo"}


def default_tones() -> Dict[str, Dict[str, Any]]:
    return {t: {"style": captions.TONES[t], "temperature": captions.TEMPERATURES[t]} for t in captions.TONES}


class TextsError(ValueError):
    pass


def _read(raw: Optional[str]) -> Dict[str, Any]:
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def effective(raw: Optional[str]) -> Tuple[Dict[str, str], Dict[str, Dict[str, Any]]]:
    """(avisos, tons) valendo agora: o padrão com o que foi salvo por cima."""
    saved = _read(raw)
    notices = dict(DEFAULT_NOTICES)
    for k, v in (saved.get("notices") or {}).items():
        if k in notices and isinstance(v, str) and v.strip():
            notices[k] = v.strip()
    tones = default_tones()
    for t, spec in (saved.get("tones") or {}).items():
        if t in tones and isinstance(spec, dict):
            if isinstance(spec.get("style"), str) and spec["style"].strip():
                tones[t]["style"] = spec["style"].strip()
            if isinstance(spec.get("temperature"), (int, float)):
                tones[t]["temperature"] = float(spec["temperature"])
    return notices, tones


def validate(notices: Dict[str, Any], tones: Dict[str, Any]) -> None:
    for k, v in notices.items():
        if k not in DEFAULT_NOTICES:
            raise TextsError(f"aviso desconhecido: {k}")
        if not isinstance(v, str) or not v.strip():
            raise TextsError(f"{NOTICE_LABELS[k]} não pode ficar vazio (use Restaurar padrão)")
        if len(v) > NOTICE_MAX[k] or "\n" in v.strip():
            raise TextsError(f"{NOTICE_LABELS[k]}: use uma linha de até {NOTICE_MAX[k]} caracteres")
    if "disclaimer" in notices and REQUIRED_PHRASE.lower() not in notices["disclaimer"].lower():
        raise TextsError(f'O aviso educacional precisa conter a frase: "{REQUIRED_PHRASE}"')
    for t, spec in tones.items():
        if t not in captions.TONES:
            raise TextsError(f"tom desconhecido: {t}")
        if not isinstance(spec, dict):
            raise TextsError(f"tom {t}: formato inválido")
        style = spec.get("style")
        if not isinstance(style, str) or not style.strip() or len(style) > STYLE_MAX:
            raise TextsError(f"{TONE_LABELS[t]}: o estilo precisa ter texto, com até {STYLE_MAX} caracteres")
        temp = spec.get("temperature")
        if not isinstance(temp, (int, float)) or isinstance(temp, bool) or not 0 <= float(temp) <= 1.2:
            raise TextsError(f"{TONE_LABELS[t]}: a temperatura vai de 0 a 1,2")


def merge_and_dump(raw: Optional[str], notices: Dict[str, Any], tones: Dict[str, Any]) -> str:
    """Valida o que chegou, junta ao já salvo e devolve o JSON só com o que difere do padrão."""
    validate(notices, tones)
    cur_n, cur_t = effective(raw)
    cur_n.update({k: v.strip() for k, v in notices.items()})
    for t, spec in tones.items():
        cur_t[t] = {"style": spec["style"].strip(), "temperature": float(spec["temperature"])}
    out_n = {k: v for k, v in cur_n.items() if v != DEFAULT_NOTICES[k]}
    base = default_tones()
    out_t = {t: s for t, s in cur_t.items() if s != base[t]}
    return json.dumps({"notices": out_n, "tones": out_t}, ensure_ascii=False, separators=(",", ":")) if (out_n or out_t) else ""


def view(raw: Optional[str], meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    notices, tones = effective(raw)
    return {
        "ok": True,
        "notices": notices,
        "notice_defaults": DEFAULT_NOTICES,
        "notice_labels": NOTICE_LABELS,
        "tones": tones,
        "tone_defaults": default_tones(),
        "tone_labels": TONE_LABELS,
        "updated_at": (meta or {}).get("updated_at"),
        "updated_by": (meta or {}).get("updated_by"),
    }
