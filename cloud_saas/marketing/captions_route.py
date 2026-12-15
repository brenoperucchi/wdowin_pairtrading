# -*- coding: utf-8 -*-
"""Rota de legendas com IA para a tela de Marketing (somente admin).

Chama o llm-gateway pela tailnet (`MW_GATEWAY_URL`, ex.: https://omarchy.<tailnet>.ts.net:8444). A chave do projeto
aprovado no gateway vem de `MW_GATEWAY_KEY` ou de `MW_GATEWAY_KEY_FILE` e nunca volta na resposta. As regras e travas
(números, termos proibidos, hashtags) ficam em `cloud_saas/captions.py`.
`MW_GATEWAY_ADDR` fixa o IP da tailnet quando o servidor não resolve nomes `.ts.net` (caso do ks4).
"""

from __future__ import annotations

import os
import pathlib
from typing import Any, Callable

from fastapi import APIRouter, Depends, FastAPI
from pydantic import BaseModel, Field

from cloud_saas import caption_texts, captions

DEFAULT_GATEWAY_URL = "https://omarchy.tail1825b8.ts.net:8444"
DEFAULT_PROJECT = "magicwalls-ks4"


class TextsIn(BaseModel):
    notices: dict = Field(default_factory=dict)
    tones: dict = Field(default_factory=dict)


class CaptionIn(BaseModel):
    body: str = Field(default="", max_length=4000)
    asset: str = Field(default="", max_length=16)
    tone: str = Field(default=captions.DEFAULT_TONE, max_length=24)


def _config() -> captions.GatewayConfig:
    key_file = os.environ.get("MW_GATEWAY_KEY_FILE", "").strip()
    return captions.GatewayConfig(
        url=os.environ.get("MW_GATEWAY_URL", DEFAULT_GATEWAY_URL).strip(),
        key_file=pathlib.Path(key_file) if key_file else None,
        project=os.environ.get("MW_GATEWAY_PROJECT", DEFAULT_PROJECT).strip(),
        key=os.environ.get("MW_GATEWAY_KEY", "").strip(),
        addr=os.environ.get("MW_GATEWAY_ADDR", "").strip(),
    )


def register_captions(app: FastAPI, auth_admin: Callable[..., Any], db: Any = None) -> None:
    router = APIRouter(prefix="/api/v1/admin/marketing", tags=["marketing"])

    @router.get("/caption/status")
    def caption_status(_user: dict = Depends(auth_admin)):
        cfg = _config()
        try:
            captions.load_key(cfg)
            return {"ok": True, "key": True}
        except captions.BridgeError as exc:
            return {"ok": False, "key": False, "detail": exc.detail}

    def _saved() -> tuple:
        row = (db.get_billing_settings() or {}).get(caption_texts.SETTING_KEY) if db is not None else None
        return (row or {}).get("value", ""), row

    @router.get("/caption-texts")
    def get_texts(_user: dict = Depends(auth_admin)):
        raw, row = _saved()
        return caption_texts.view(raw, row)

    @router.put("/caption-texts")
    def put_texts(payload: TextsIn, user: dict = Depends(auth_admin)):
        from cloud_saas.app import ApiRuleError  # import tardio: evita ciclo com app.py
        raw, _ = _saved()
        try:
            dumped = caption_texts.merge_and_dump(raw, payload.notices, payload.tones)
        except caption_texts.TextsError as exc:
            raise ApiRuleError(422, "CAPTION_TEXTS_INVALID", str(exc))
        actor = str(user.get("email") or "admin")
        if dumped:
            db.put_billing_setting(caption_texts.SETTING_KEY, dumped, False, actor)
        else:
            db.delete_billing_setting(caption_texts.SETTING_KEY)
        db.add_billing_settings_audit(caption_texts.SETTING_KEY, "set", actor, "textos da legenda")
        raw, row = _saved()
        return caption_texts.view(raw, row)

    @router.delete("/caption-texts")
    def reset_texts(user: dict = Depends(auth_admin)):
        actor = str(user.get("email") or "admin")
        db.delete_billing_setting(caption_texts.SETTING_KEY)
        db.add_billing_settings_audit(caption_texts.SETTING_KEY, "clear", actor, "textos da legenda: padrão restaurado")
        return caption_texts.view("", None)

    @router.post("/caption")
    def caption(payload: CaptionIn, _user: dict = Depends(auth_admin)):
        try:
            _, tones = caption_texts.effective(_saved()[0])
            return captions.suggest(_config(), payload.body, payload.asset, payload.tone, tones)
        except captions.BridgeError as exc:
            from cloud_saas.app import ApiRuleError  # import tardio: evita ciclo com app.py

            raise ApiRuleError(exc.status, f"CAPTION_{exc.code}", exc.detail)

    app.include_router(router)
