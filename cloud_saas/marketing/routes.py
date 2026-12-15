# -*- coding: utf-8 -*-
"""Rotas administrativas do módulo de marketing (somente plano admin) e rota pública da mídia.

Regras que o servidor impõe, independentemente do navegador:
- nada é publicado sem aprovação explícita do post e sem `confirm: true` na chamada de publicar;
- por padrão a publicação é simulada (MW_MARKETING_LIVE != "1"): registra o evento e não chama a Meta;
- chave geral liga/desliga e limite de publicações por 24 h por canal;
- legenda precisa do aviso fixo; mídia é validada por tipo, tamanho e assinatura do arquivo.
"""

from __future__ import annotations

import os
import secrets
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from cloud_saas.marketing.channels import ChannelError, InstagramChannel, is_permission_error
from cloud_saas.marketing.compliance import check_caption, describe
from cloud_saas.marketing.store import MarketingStore

DISCLAIMER = "Conteúdo educacional. Sem recomendação de investimento."
CHANNELS = ("instagram",)
KINDS = ("morning", "end_of_day", "other")
CAPTION_MAX = 2200
HASHTAGS_MAX = 30
MEDIA_RULES = {
    "image/png": ("image", "png", 8 * 1024 * 1024),
    "image/jpeg": ("image", "jpg", 8 * 1024 * 1024),
    "video/mp4": ("video", "mp4", 100 * 1024 * 1024),
}
EDITABLE = ("draft", "approved", "rejected", "failed")


class CreatePostBody(BaseModel):
    channel: str = "instagram"
    kind: str = "other"
    asset: str = ""
    ref_date: str = ""
    caption: str = ""


class EditPostBody(BaseModel):
    caption: str


class PublishBody(BaseModel):
    confirm: bool = False


class SwitchBody(BaseModel):
    enabled: bool


class InstagramSettingsBody(BaseModel):
    token: Optional[str] = None
    user_id: Optional[str] = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _problem(status: int, code: str, detail: str):
    from cloud_saas.app import ApiRuleError  # import tardio: evita ciclo com app.py

    raise ApiRuleError(status, code, detail)


def _magic_ok(media_type: str, data: bytes) -> bool:
    if media_type == "image/png":
        return data[:8] == b"\x89PNG\r\n\x1a\n"
    if media_type == "image/jpeg":
        return data[:3] == b"\xff\xd8\xff"
    if media_type == "video/mp4":
        return data[4:8] == b"ftyp"
    return False


def _default_runner(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, daemon=True).start()


def register_marketing(
    app: FastAPI,
    cfg: Any,
    auth_admin: Callable[..., dict],
    *,
    store: Optional[MarketingStore] = None,
    channel_factory: Optional[Callable[[], dict]] = None,
    settings: Any = None,   # BillingSettings: token e ID do Instagram salvos no painel valem mais que o ambiente
    runner: Optional[Callable[[Callable[[], None]], None]] = None,
) -> MarketingStore:
    runner = runner or _default_runner  # resolvido na hora do registro (permite trocar o executor nos testes)
    base_dir = os.path.dirname(cfg.db_path) or "."
    store = store or MarketingStore(os.path.join(base_dir, "marketing.db"))
    media_dir = os.environ.get("MW_MARKETING_DIR", os.path.join(base_dir, "marketing-media"))
    os.makedirs(media_dir, exist_ok=True)

    def _channels() -> dict:
        if channel_factory is not None:
            return channel_factory()
        ig_id = settings.get("meta_ig_user_id") if settings is not None else os.environ.get("MW_META_IG_USER_ID", "")
        ig_token = settings.get("meta_ig_token") if settings is not None else os.environ.get("MW_META_IG_TOKEN", "")
        return {
            "instagram": InstagramChannel(
                ig_id,
                ig_token,
                os.environ.get("MW_META_GRAPH_VERSION", "v26.0"),
            )
        }

    def _live() -> bool:
        return os.environ.get("MW_MARKETING_LIVE", "0").strip() == "1"

    def _public_base() -> str:
        return os.environ.get("MW_PUBLIC_BASE_URL", "https://api.magicwalls.com.br").rstrip("/")

    def _daily_limit() -> int:
        try:
            return int(os.environ.get("MW_MARKETING_DAILY_LIMIT", "20"))
        except ValueError:
            return 20

    def _view(post: dict) -> dict:
        out = {k: v for k, v in post.items() if k not in ("media_path", "media_token")}
        out["has_media"] = bool(post.get("media_path"))
        out["media_url"] = (
            f"{_public_base()}/m/{post['media_token']}"
            if post.get("media_token") and post["status"] in ("approved", "publishing")
            else ""
        )
        return out

    def _remote_view(r: dict) -> dict:
        return {k: r[k] for k in ("external_id", "media_type", "product_type", "permalink", "caption", "posted_at",
                                  "like_count", "comments_count", "metrics", "fetched_at", "missing")}

    def _need(post_id: str) -> dict:
        post = store.get_post(post_id)
        if not post:
            _problem(404, "POST_NOT_FOUND", "Post não encontrado.")
        return post  # type: ignore[return-value]

    def _actor(user: dict) -> str:
        return str(user.get("email") or user.get("id") or "admin")

    def _remove_file(path: str) -> None:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass

    def _bot_emails() -> set:
        raw = os.environ.get("MW_MARKETING_BOT_EMAILS", "")
        return {e.strip().lower() for e in raw.split(",") if e.strip()}

    def human_admin(user: dict = Depends(auth_admin)) -> dict:
        """Contas de automação (MW_MARKETING_BOT_EMAILS) só criam rascunho e enviam mídia; quem aprova e publica é gente."""
        if str(user.get("email") or "").strip().lower() in _bot_emails():
            _problem(403, "BOT_NOT_ALLOWED", "Conta de automação não pode aprovar, publicar nem mudar chaves.")
        return user

    router = APIRouter(prefix="/api/v1/admin/marketing", tags=["marketing"])

    @router.get("/status")
    def status(_user: dict = Depends(auth_admin)):
        return {
            "ok": True,
            "enabled": store.get_switch("enabled", "1") == "1",
            "live": _live(),
            "daily_limit": _daily_limit(),
            "channels": {name: {"configured": ch.configured} for name, ch in _channels().items()},
            "counts": store.counts_by_status(),
        }

    @router.put("/switch")
    def switch(body: SwitchBody, user: dict = Depends(human_admin)):
        store.set_switch("enabled", "1" if body.enabled else "0")
        store.add_event("-", _actor(user), "switch", {"enabled": body.enabled})
        return {"ok": True, "enabled": body.enabled}

    @router.get("/instagram")
    def instagram_settings(_user: dict = Depends(auth_admin)):
        if settings is None:
            _problem(404, "SETTINGS_UNAVAILABLE", "Configuração pelo painel indisponível.")
        return {"ok": True, **settings.instagram_view()}

    @router.put("/instagram")
    def instagram_settings_save(body: InstagramSettingsBody, user: dict = Depends(human_admin)):
        if settings is None:
            _problem(404, "SETTINGS_UNAVAILABLE", "Configuração pelo painel indisponível.")
        from cloud_saas.billing.settings import SettingsError
        changed = []
        try:
            for field, key in (("user_id", "meta_ig_user_id"), ("token", "meta_ig_token")):
                raw = getattr(body, field)
                if raw is not None and raw.strip():
                    settings.save(key, raw, _actor(user))
                    changed.append(field)
        except SettingsError as exc:
            _problem(422, "INSTAGRAM_SETTINGS_INVALID", str(exc))
        if not changed:
            _problem(422, "NOTHING_TO_SAVE", "Preencha o token ou o ID da conta.")
        store.add_event("-", _actor(user), "instagram_settings", {"fields": changed})   # nunca o valor
        return {"ok": True, **settings.instagram_view()}

    @router.delete("/instagram/{field}")
    def instagram_settings_clear(field: str, user: dict = Depends(human_admin)):
        if settings is None:
            _problem(404, "SETTINGS_UNAVAILABLE", "Configuração pelo painel indisponível.")
        key = {"token": "meta_ig_token", "user_id": "meta_ig_user_id"}.get(field)
        if key is None:
            _problem(404, "UNKNOWN_FIELD", "Campo desconhecido.")
        settings.clear(key, _actor(user))
        store.add_event("-", _actor(user), "instagram_settings_clear", {"field": field})
        return {"ok": True, **settings.instagram_view()}

    @router.get("/channels/{channel}/check")
    def check_channel(channel: str, _user: dict = Depends(human_admin)):
        ch = _channels().get(channel)
        if ch is None:
            _problem(404, "CHANNEL_NOT_FOUND", "Canal desconhecido.")
        try:
            return {"ok": True, **ch.check_account()}
        except ChannelError as exc:
            _problem(502, "CHANNEL_ERROR", str(exc))

    @router.get("/posts")
    def list_posts(status: str = "", channel: str = "", limit: int = 100, _user: dict = Depends(auth_admin)):
        remote = {r["external_id"]: r for r in store.list_remote()}
        out = []
        for p in store.list_posts(status=status, channel=channel, limit=limit):
            v = _view(p)
            r = remote.get(p.get("external_id") or "")
            v["remote"] = _remote_view(r) if r else None
            out.append(v)
        return {"ok": True, "posts": out}

    @router.get("/remote")
    def list_remote(_user: dict = Depends(auth_admin)):
        """Mídias da conta na Meta que NÃO vieram do nosso sistema (postadas no app ou antes da automação)."""
        ours = {p["external_id"] for p in store.list_posts(limit=500) if p.get("external_id")}
        return {
            "ok": True,
            "external": [_remote_view(r) for r in store.list_remote() if r["external_id"] not in ours],
            "last_sync": store.get_switch("last_sync", ""),
            "last_sync_error": store.get_switch("last_sync_error", ""),
        }

    @router.post("/sync")
    def sync(limit: int = 50, user: dict = Depends(human_admin)):
        """Lê da Meta as mídias da conta e as métricas de cada uma. Só leitura: nunca publica nem altera nada lá."""
        ch = _channels().get("instagram")
        if ch is None or not ch.configured:
            _problem(409, "NOT_CONFIGURED", "O Instagram não está configurado no servidor.")
        limit = max(1, min(int(limit), 100))
        try:
            items, _ = ch.list_media(limit)
        except ChannelError as exc:
            store.set_switch("last_sync_error", str(exc))
            _problem(502, "META_PERMISSION" if is_permission_error(exc) else "CHANNEL_ERROR", str(exc))
        insights_error = ""
        with_metrics = 0
        for it in items:
            metrics = None
            if not insights_error:
                try:
                    metrics = ch.media_insights(str(it["id"]))
                    with_metrics += 1
                except ChannelError as exc:
                    # Sem permissão de insights: guarda curtidas e comentários (vêm no próprio item) e não insiste.
                    # Falha pontual (ex.: mídia sem métricas) não para a sincronização: segue para a próxima.
                    if is_permission_error(exc):
                        insights_error = str(exc)
            store.upsert_remote(
                {
                    "external_id": str(it["id"]), "media_type": it.get("media_type", ""),
                    "product_type": it.get("media_product_type", ""), "permalink": it.get("permalink", ""),
                    "caption": it.get("caption", ""), "posted_at": it.get("timestamp", ""),
                    "like_count": it.get("like_count"), "comments_count": it.get("comments_count"),
                },
                metrics,
            )
        gone = 0
        stamps = sorted(it.get("timestamp", "") for it in items if it.get("timestamp"))
        if stamps:
            gone = store.mark_missing("instagram", [str(it["id"]) for it in items], stamps[0])
        store.set_switch("last_sync", _now_iso())
        store.set_switch("last_sync_error", insights_error)
        store.add_event("-", _actor(user), "sync", {"media": len(items), "with_metrics": with_metrics, "missing": gone})
        return {"ok": True, "synced": len(items), "with_metrics": with_metrics, "removed_on_instagram": gone, "insights_error": insights_error}

    def _delete_on_instagram(post: dict, actor: str) -> dict:
        """Apaga o post publicado no Instagram (irreversível). Em simulação só registra o evento."""
        ext = str(post.get("external_id") or "")
        if not ext:
            _problem(409, "NO_EXTERNAL_ID", "Este post não tem o id do Instagram: apague no app.")
        channel = _channels().get(post["channel"])
        if channel is None or not channel.configured:
            _problem(409, "CHANNEL_NOT_CONFIGURED", "O canal não está configurado no servidor.")
        remote = next((r for r in store.list_remote() if r["external_id"] == ext), None)
        if remote and remote["missing"]:
            _problem(409, "ALREADY_REMOVED", "Esta publicação já foi removida do Instagram.")
        if not _live():
            store.add_event(post["id"], actor, "dry_run_delete", {"external_id": ext})
            return {"ok": True, "dry_run": True}
        try:
            channel.delete_media(ext)
        except ChannelError as exc:
            store.add_event(post["id"], actor, "delete_failed", {"code": exc.code, "error": str(exc)[:400]})
            _problem(502, "META_PERMISSION" if is_permission_error(exc) else "CHANNEL_ERROR", str(exc))
        store.mark_remote_removed(ext)
        store.add_event(post["id"], actor, "deleted_on_instagram", {"external_id": ext})
        return {"ok": True, "removed": True}

    @router.delete("/posts/{post_id}")
    def delete_post(post_id: str, confirm: bool = False, user: dict = Depends(human_admin)):
        post = _need(post_id)
        if post["status"] == "publishing":
            _problem(409, "PUBLISHING_NOW", "O post está sendo publicado agora. Espere terminar.")
        if post["status"] == "published":
            # Apagar do Instagram é irreversível: pede confirmação explícita e mantém o registro do post.
            if not confirm:
                _problem(400, "CONFIRM_REQUIRED", "Apagar do Instagram não tem volta. Confirme com confirm=true.")
            return _delete_on_instagram(post, _actor(user))
        if post["status"] == "approved":
            _problem(409, "WITHDRAW_FIRST", "Tire o post da fila antes de apagá-lo.")
        _remove_file(post.get("media_path") or "")
        store.delete_post(post_id)
        store.add_event("-", _actor(user), "post_deleted", {"id": post_id, "asset": post["asset"], "ref_date": post["ref_date"], "status": post["status"]})
        return {"ok": True}

    @router.post("/posts/{post_id}/withdraw")
    def withdraw(post_id: str, user: dict = Depends(human_admin)):
        """Tira da fila um post aprovado que ainda não foi publicado: volta a rascunho, sem perder legenda nem mídia."""
        post = _need(post_id)
        if post["status"] != "approved":
            _problem(409, "NOT_APPROVED", "Só um post aprovado e ainda não publicado pode sair da fila.")
        post = store.update_post(post_id, status="draft", approved_by="", approved_at="")
        store.add_event(post_id, _actor(user), "withdrawn")
        return {"ok": True, "post": _view(post)}

    @router.post("/posts")
    def create_post(body: CreatePostBody, user: dict = Depends(auth_admin)):
        if body.channel not in CHANNELS:
            _problem(400, "BAD_CHANNEL", "Canal não suportado.")
        if body.kind not in KINDS:
            _problem(400, "BAD_KIND", "Tipo de post inválido.")
        asset, ref_date = body.asset.upper()[:8], body.ref_date[:10]
        if body.kind != "other" and asset and ref_date:
            existing = store.find_active(channel=body.channel, kind=body.kind, asset=asset, ref_date=ref_date)
            if existing:
                _problem(409, "POST_EXISTS", f"Já existe um post ativo para este caso: {existing['id']}")
        post = store.create_post(
            channel=body.channel, kind=body.kind, asset=asset, ref_date=ref_date,
            caption=body.caption, actor=_actor(user),
        )
        return {"ok": True, "post": _view(post)}

    @router.get("/posts/{post_id}")
    def get_post(post_id: str, _user: dict = Depends(auth_admin)):
        return {"ok": True, "post": _view(_need(post_id)), "events": store.list_events(post_id)}

    def _reopen_if_approved(post: dict, actor: str, why: str) -> dict:
        if post["status"] == "approved":
            post = store.update_post(post["id"], status="draft", approved_by="", approved_at="")
            store.add_event(post["id"], actor, "approval_reset", {"why": why})
        return post

    @router.patch("/posts/{post_id}")
    def edit_post(post_id: str, body: EditPostBody, user: dict = Depends(auth_admin)):
        post = _need(post_id)
        if post["status"] not in EDITABLE:
            _problem(409, "NOT_EDITABLE", "Post em publicação ou já publicado não pode ser editado.")
        if body.caption == post["caption"]:
            return {"ok": True, "post": _view(post), "changed": False}
        post = store.update_post(post_id, caption=body.caption)
        store.add_event(post_id, _actor(user), "caption_edited", {"length": len(body.caption)})
        post = _reopen_if_approved(post, _actor(user), "caption_edited")
        return {"ok": True, "post": _view(post), "changed": True}

    @router.post("/posts/{post_id}/media")
    async def upload_media(post_id: str, request: Request, user: dict = Depends(auth_admin)):
        post = _need(post_id)
        if post["status"] not in EDITABLE:
            _problem(409, "NOT_EDITABLE", "Post em publicação ou já publicado não pode receber mídia.")
        ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        rule = MEDIA_RULES.get(ctype)
        if rule is None:
            _problem(415, "BAD_MEDIA_TYPE", "Use image/png, image/jpeg ou video/mp4.")
        media_kind, ext, max_bytes = rule
        data = await request.body()
        if not data:
            _problem(400, "EMPTY_MEDIA", "Arquivo vazio.")
        if len(data) > max_bytes:
            _problem(413, "MEDIA_TOO_LARGE", f"Limite de {max_bytes // (1024 * 1024)} MB para este tipo.")
        if not _magic_ok(ctype, data):
            _problem(400, "BAD_MEDIA_CONTENT", "O conteúdo do arquivo não corresponde ao tipo informado.")
        token = secrets.token_urlsafe(24)
        path = os.path.join(media_dir, f"{token}.{ext}")
        with open(path, "wb") as fh:
            fh.write(data)
        _remove_file(post["media_path"])
        post = store.update_post(post_id, media_path=path, media_type=media_kind, media_token=token)
        store.add_event(post_id, _actor(user), "media_uploaded", {"type": ctype, "bytes": len(data)})
        post = _reopen_if_approved(post, _actor(user), "media_replaced")
        return {"ok": True, "post": _view(post)}

    @router.get("/posts/{post_id}/media")
    def preview_media(post_id: str, _user: dict = Depends(auth_admin)):
        post = _need(post_id)
        if not post["media_path"] or not os.path.exists(post["media_path"]):
            _problem(404, "MEDIA_NOT_FOUND", "O post não tem mídia.")
        ext = post["media_path"].rsplit(".", 1)[-1]
        ctype = {"png": "image/png", "jpg": "image/jpeg", "mp4": "video/mp4"}[ext]
        return FileResponse(post["media_path"], media_type=ctype, headers={"Cache-Control": "no-store"})

    @router.post("/posts/{post_id}/approve")
    def approve(post_id: str, user: dict = Depends(human_admin)):
        post = _need(post_id)
        if post["status"] != "draft":
            _problem(409, "NOT_DRAFT", "Só rascunho pode ser aprovado.")
        caption = post["caption"].strip()
        if not caption:
            _problem(422, "CAPTION_REQUIRED", "A legenda está vazia.")
        if DISCLAIMER.lower() not in caption.lower():
            _problem(422, "DISCLAIMER_REQUIRED", f'A legenda precisa conter: "{DISCLAIMER}"')
        if len(caption) > CAPTION_MAX:
            _problem(422, "CAPTION_TOO_LONG", f"Máximo de {CAPTION_MAX} caracteres.")
        if caption.count("#") > HASHTAGS_MAX:
            _problem(422, "TOO_MANY_HASHTAGS", f"Máximo de {HASHTAGS_MAX} hashtags.")
        violations = check_caption(caption)
        if violations:
            _problem(422, "COMPLIANCE_FAILED", f"A legenda tem termos que o Brand Bible proíbe: {describe(violations)}.")
        if not post["media_path"] or not os.path.exists(post["media_path"]):
            _problem(422, "MEDIA_REQUIRED", "O post não tem mídia.")
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        post = store.update_post(post_id, status="approved", approved_by=_actor(user), approved_at=now)
        store.add_event(post_id, _actor(user), "approved")
        return {"ok": True, "post": _view(post)}

    @router.post("/posts/{post_id}/reject")
    def reject(post_id: str, user: dict = Depends(human_admin)):
        post = _need(post_id)
        if post["status"] not in ("draft", "approved", "failed"):
            _problem(409, "CANNOT_REJECT", "Este post não pode ser rejeitado agora.")
        post = store.update_post(post_id, status="rejected", approved_by="", approved_at="")
        store.add_event(post_id, _actor(user), "rejected")
        return {"ok": True, "post": _view(post)}

    @router.post("/posts/{post_id}/retry")
    def retry(post_id: str, user: dict = Depends(human_admin)):
        post = _need(post_id)
        if post["status"] != "failed":
            _problem(409, "NOT_FAILED", "Só post com falha pode ser reenviado.")
        post = store.update_post(post_id, status="draft", error="")
        store.add_event(post_id, _actor(user), "retry_requested")
        return {"ok": True, "post": _view(post)}

    def _publish_job(post_id: str, actor: str) -> None:
        post = store.get_post(post_id)
        if not post:
            return
        channel = _channels().get(post["channel"])
        try:
            if channel is None:
                raise ChannelError("CHANNEL_NOT_FOUND", "canal desconhecido")
            external = channel.publish(
                media_url=f"{_public_base()}/m/{post['media_token']}",
                media_type=post["media_type"],
                caption=post["caption"],
            )
        except ChannelError as exc:
            store.update_post(post_id, status="failed", error=str(exc)[:400])
            store.add_event(post_id, actor, "publish_failed", {"code": exc.code, "error": str(exc)[:400]})
            return
        except Exception as exc:  # falha inesperada nunca deixa o post preso em "publishing"
            store.update_post(post_id, status="failed", error=f"{type(exc).__name__}")
            store.add_event(post_id, actor, "publish_failed", {"code": "UNEXPECTED", "error": type(exc).__name__})
            return
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        store.update_post(post_id, status="published", external_id=external, published_at=now, error="")
        store.add_event(post_id, actor, "published", {"external_id": external})
        _remove_file(post["media_path"])

    @router.post("/posts/{post_id}/publish")
    def publish(post_id: str, body: PublishBody, user: dict = Depends(human_admin)):
        post = _need(post_id)
        actor = _actor(user)
        if store.get_switch("enabled", "1") != "1":
            _problem(409, "MARKETING_DISABLED", "As publicações estão desligadas pela chave geral.")
        if not body.confirm:
            _problem(400, "CONFIRM_REQUIRED", "Confirme a publicação com confirm=true.")
        if post["status"] != "approved":
            _problem(409, "NOT_APPROVED", "O post precisa estar aprovado.")
        channel = _channels().get(post["channel"])
        if channel is None or not channel.configured:
            _problem(409, "CHANNEL_NOT_CONFIGURED", "O canal não está configurado no servidor.")
        since = (datetime.now(timezone.utc) - timedelta(hours=24)).replace(microsecond=0).isoformat()
        if store.count_published_since(post["channel"], since) >= _daily_limit():
            _problem(429, "DAILY_LIMIT", "Limite diário de publicações atingido.")
        if not _live():
            store.add_event(post_id, actor, "dry_run_publish", {"channel": post["channel"]})
            return {"ok": True, "dry_run": True, "post": _view(post)}
        if not store.claim_for_publishing(post_id):
            _problem(409, "ALREADY_PUBLISHING", "Este post já está sendo publicado.")
        store.add_event(post_id, actor, "publish_started")
        runner(lambda: _publish_job(post_id, actor))
        return {"ok": True, "dry_run": False, "post": _view(store.get_post(post_id))}

    app.include_router(router)

    @app.get("/m/{token}", include_in_schema=False)
    def public_media(token: str):
        """Rota pública para a Meta buscar a mídia. Só responde enquanto o post está aprovado ou em publicação."""
        from fastapi import HTTPException

        post = store.get_post_by_token(token)
        if not post or post["status"] not in ("approved", "publishing") or not os.path.exists(post["media_path"]):
            raise HTTPException(status_code=404)
        ctype = {"png": "image/png", "jpg": "image/jpeg", "mp4": "video/mp4"}[post["media_path"].rsplit(".", 1)[-1]]
        return FileResponse(post["media_path"], media_type=ctype, headers={"Cache-Control": "no-store"})

    return store
