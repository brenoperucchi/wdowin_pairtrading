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

from cloud_saas import captions

DEFAULT_GATEWAY_URL = "https://omarchy.tail1825b8.ts.net:8444"
DEFAULT_PROJECT = "magicwalls-ks4"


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


def register_captions(app: FastAPI, auth_admin: Callable[..., Any]) -> None:
    router = APIRouter(prefix="/api/v1/admin/marketing", tags=["marketing"])

    @router.get("/caption/status")
    def caption_status(_user: dict = Depends(auth_admin)):
        cfg = _config()
        try:
            captions.load_key(cfg)
            return {"ok": True, "key": True}
        except captions.BridgeError as exc:
            return {"ok": False, "key": False, "detail": exc.detail}

    @router.post("/caption")
    def caption(payload: CaptionIn, _user: dict = Depends(auth_admin)):
        try:
            return captions.suggest(_config(), payload.body, payload.asset, payload.tone)
        except captions.BridgeError as exc:
            from cloud_saas.app import ApiRuleError  # import tardio: evita ciclo com app.py

            raise ApiRuleError(exc.status, f"CAPTION_{exc.code}", exc.detail)

    app.include_router(router)
