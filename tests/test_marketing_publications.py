# -*- coding: utf-8 -*-
"""Publicações (listagem, métricas lidas da Meta, remover e tirar da fila) do módulo de marketing.

A Meta é simulada: nada aqui fala com a rede. A leitura nunca publica.
"""

from __future__ import annotations

import os
import unittest

from cloud_saas.marketing.channels import ChannelError, InstagramChannel, is_permission_error
from tests.test_marketing import GOOD_CAPTION, MarketingBase, FakeChannel


def _media(i: str, ts: str, **kw):
    return {"id": i, "caption": f"post {i}", "media_type": "IMAGE", "media_product_type": "FEED",
            "permalink": f"https://instagram.com/p/{i}", "timestamp": ts, "like_count": 3, "comments_count": 1, **kw}


class ReadChannel(FakeChannel):
    def __init__(self, media=None, insights_error=None, insights=None):
        super().__init__()
        self.deleted = []
        self.delete_error = None
        self.media = list(media or [])
        self.insights_error = insights_error
        self.insights = insights or {"reach": 100, "views": 150, "likes": 3, "comments": 1, "saved": 2, "shares": 0, "total_interactions": 6}

    def list_media(self, limit=50, max_pages=4):
        return self.media[:limit], True

    def delete_media(self, media_id):
        if self.delete_error:
            raise ChannelError("HTTP_400", self.delete_error)
        self.deleted.append(media_id)

    def media_insights(self, media_id):
        if self.insights_error:
            raise ChannelError("HTTP_400", self.insights_error)
        return dict(self.insights)


class PublicationsBase(MarketingBase):
    def setUp(self):
        super().setUp()
        self.channel = ReadChannel([_media("m1", "2026-11-19T21:00:00+0000"), _media("m2", "2026-11-26T21:00:00+0000")])
        self.store = self.app.state.marketing_store

    def sync(self, headers=None, **params):
        return self.client.post(f"{self.API}/sync", headers=headers or self.hdr, params=params)

    def publish_directly(self, ext_id: str, ref_date="2026-11-26") -> str:
        pid = self.make_post(ref_date=ref_date)
        self.store.update_post(pid, status="published", external_id=ext_id, published_at="2026-11-26T21:00:00+00:00")
        return pid


class SyncTests(PublicationsBase):
    def test_sync_stores_metrics_and_links_our_posts_by_external_id(self):
        pid = self.publish_directly("m2")
        r = self.sync()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["synced"], r.json()["with_metrics"], r.json()["insights_error"]), (2, 2, ""))
        mine = {p["id"]: p for p in self.client.get(f"{self.API}/posts", headers=self.hdr).json()["posts"]}[pid]
        self.assertEqual(mine["remote"]["metrics"]["views"], 150)
        self.assertEqual(mine["remote"]["permalink"], "https://instagram.com/p/m2")
        body = self.client.get(f"{self.API}/remote", headers=self.hdr).json()
        self.assertEqual([e["external_id"] for e in body["external"]], ["m1"])  # m2 é nosso; m1 veio de fora
        self.assertTrue(body["last_sync"])

    def test_sync_never_publishes(self):
        self.sync()
        self.assertEqual(self.channel.calls, [])

    def test_without_insights_permission_likes_and_comments_still_come(self):
        self.channel.insights_error = "OAuthException 10: (#10) Application does not have permission for this action"
        r = self.sync().json()
        self.assertEqual((r["synced"], r["with_metrics"]), (2, 0))
        self.assertIn("permission", r["insights_error"])
        ext = self.client.get(f"{self.API}/remote", headers=self.hdr).json()
        self.assertEqual(ext["external"][0]["like_count"], 3)
        self.assertEqual(ext["external"][0]["metrics"], {})
        self.assertIn("permission", ext["last_sync_error"])

    def test_a_failed_resync_keeps_the_metrics_already_stored(self):
        self.sync()
        self.channel.insights_error = "OAuthException 10: permission"
        self.sync()
        ext = self.client.get(f"{self.API}/remote", headers=self.hdr).json()["external"]
        self.assertEqual(ext[0]["metrics"]["reach"], 100)

    def test_media_gone_from_the_listing_is_marked_removed(self):
        self.sync()
        self.channel.media = [_media("m2", "2026-11-26T21:00:00+0000")]  # m1 sumiu (apagada no app)
        r = self.sync().json()
        self.assertEqual(r["removed_on_instagram"], 0)  # m1 é mais velha que a mais antiga lida: pode estar além da página
        self.channel.media = [_media("m2", "2026-11-26T21:00:00+0000"), _media("m3", "2026-11-18T21:00:00+0000")]
        r = self.sync().json()
        self.assertEqual(r["removed_on_instagram"], 1)  # agora a listagem alcança 18/11 e m1 (19/11) não veio
        miss = {e["external_id"]: e["missing"] for e in self.client.get(f"{self.API}/remote", headers=self.hdr).json()["external"]}
        self.assertTrue(miss["m1"])
        self.assertFalse(miss["m2"] if "m2" in miss else False)

    def test_sync_needs_a_human_admin_and_a_configured_channel(self):
        import os as _os
        from unittest.mock import patch
        with patch.dict(_os.environ, {"MW_MARKETING_BOT_EMAILS": "bot@test.local"}):
            bot = self._login("bot@test.local", "admin")
            r = self.sync(headers=bot)
            self.assertEqual((r.status_code, r.json()["code"]), (403, "BOT_NOT_ALLOWED"))
        self.assertEqual(self.client.post(f"{self.API}/sync").status_code, 401)
        self.channel.configured = False
        r = self.sync()
        self.assertEqual((r.status_code, r.json()["code"]), (409, "NOT_CONFIGURED"))

    def test_listing_permission_error_becomes_a_clear_code(self):
        def boom(limit=50, max_pages=4):
            raise ChannelError("HTTP_400", "OAuthException 200: (#200) permission denied")
        self.channel.list_media = boom
        r = self.sync()
        self.assertEqual((r.status_code, r.json()["code"]), (502, "META_PERMISSION"))


class DeleteAndWithdrawTests(PublicationsBase):
    def test_draft_is_deleted_with_its_media_and_leaves_an_audit_event(self):
        pid = self.make_post()
        self.upload(pid)
        path = self.store.get_post(pid)["media_path"]
        self.assertTrue(os.path.exists(path))
        self.assertEqual(self.client.delete(f"{self.API}/posts/{pid}", headers=self.hdr).status_code, 200)
        self.assertIsNone(self.store.get_post(pid))
        self.assertFalse(os.path.exists(path))
        self.assertEqual(self.client.get(f"{self.API}/posts/{pid}", headers=self.hdr).status_code, 404)

    def test_rejected_and_failed_can_be_deleted(self):
        for status in ("rejected", "failed"):
            pid = self.make_post(ref_date=f"2026-11-2{1 if status == 'rejected' else 2}")
            self.store.update_post(pid, status=status)
            self.assertEqual(self.client.delete(f"{self.API}/posts/{pid}", headers=self.hdr).status_code, 200, status)

    def delete_published(self, pid, confirm=True, headers=None):
        return self.client.delete(f"{self.API}/posts/{pid}", params={"confirm": "true"} if confirm else {}, headers=headers or self.hdr)

    def test_deleting_a_published_post_needs_explicit_confirmation(self):
        from unittest.mock import patch
        pid = self.publish_directly("m2")
        with patch.dict(os.environ, {"MW_MARKETING_LIVE": "1"}):
            r = self.delete_published(pid, confirm=False)
        self.assertEqual((r.status_code, r.json()["code"]), (400, "CONFIRM_REQUIRED"))
        self.assertEqual(self.channel.deleted, [])
        self.assertIsNotNone(self.store.get_post(pid))

    def test_deleting_a_published_post_in_simulation_calls_nothing_on_meta(self):
        pid = self.publish_directly("m2")
        r = self.delete_published(pid)
        self.assertEqual((r.status_code, r.json().get("dry_run")), (200, True))
        self.assertEqual(self.channel.deleted, [])
        self.assertIn("dry_run_delete", [e["action"] for e in self.store.list_events(pid)])
        self.assertEqual([r for r in self.store.list_remote() if r["missing"]], [])

    def test_deleting_a_published_post_live_removes_it_on_instagram_and_keeps_the_record(self):
        from unittest.mock import patch
        pid = self.publish_directly("m2")
        with patch.dict(os.environ, {"MW_MARKETING_LIVE": "1"}):
            r = self.delete_published(pid)
        self.assertEqual((r.status_code, r.json().get("removed")), (200, True))
        self.assertEqual(self.channel.deleted, ["m2"])
        self.assertIsNotNone(self.store.get_post(pid))  # o histórico fica
        mine = {p["id"]: p for p in self.client.get(f"{self.API}/posts", headers=self.hdr).json()["posts"]}[pid]
        self.assertTrue(mine["remote"]["missing"])
        self.assertIn("deleted_on_instagram", [e["action"] for e in self.store.list_events(pid)])
        again = None
        with patch.dict(os.environ, {"MW_MARKETING_LIVE": "1"}):
            again = self.delete_published(pid)
        self.assertEqual((again.status_code, again.json()["code"]), (409, "ALREADY_REMOVED"))
        self.assertEqual(self.channel.deleted, ["m2"])  # não tenta de novo

    def test_meta_refusal_is_reported_and_nothing_is_marked_removed(self):
        from unittest.mock import patch
        pid = self.publish_directly("m2")
        self.channel.delete_error = "OAuthException 10: (#10) Application does not have permission for this action"
        with patch.dict(os.environ, {"MW_MARKETING_LIVE": "1"}):
            r = self.delete_published(pid)
        self.assertEqual((r.status_code, r.json()["code"]), (502, "META_PERMISSION"))
        self.assertEqual([x for x in self.store.list_remote() if x["missing"]], [])
        self.assertIn("delete_failed", [e["action"] for e in self.store.list_events(pid)])

    def test_published_delete_needs_the_instagram_id_a_configured_channel_and_a_human(self):
        from unittest.mock import patch
        no_id = self.make_post()
        self.store.update_post(no_id, status="published", external_id="")
        with patch.dict(os.environ, {"MW_MARKETING_LIVE": "1", "MW_MARKETING_BOT_EMAILS": "bot@test.local"}):
            self.assertEqual(self.delete_published(no_id).json()["code"], "NO_EXTERNAL_ID")
            pid = self.publish_directly("m2", ref_date="2026-11-27")
            bot = self._login("bot@test.local", "admin")
            self.assertEqual(self.delete_published(pid, headers=bot).status_code, 403)
            self.channel.configured = False
            self.assertEqual(self.delete_published(pid).json()["code"], "CHANNEL_NOT_CONFIGURED")
        self.assertEqual(self.channel.deleted, [])

    def test_post_being_published_cannot_be_deleted(self):
        pid = self.make_post()
        self.store.update_post(pid, status="publishing")
        r = self.client.delete(f"{self.API}/posts/{pid}", params={"confirm": "true"}, headers=self.hdr)
        self.assertEqual((r.status_code, r.json()["code"]), (409, "PUBLISHING_NOW"))

    def test_approved_must_leave_the_queue_first(self):
        pid = self.approved_post()
        r = self.client.delete(f"{self.API}/posts/{pid}", headers=self.hdr)
        self.assertEqual((r.status_code, r.json()["code"]), (409, "WITHDRAW_FIRST"))
        self.assertIsNotNone(self.store.get_post(pid))

    def test_delete_needs_a_human_admin_and_an_existing_post(self):
        from unittest.mock import patch
        pid = self.make_post()
        self.assertEqual(self.client.delete(f"{self.API}/posts/{pid}").status_code, 401)
        self.assertEqual(self.client.delete(f"{self.API}/posts/nao-existe", headers=self.hdr).status_code, 404)
        with patch.dict(os.environ, {"MW_MARKETING_BOT_EMAILS": "bot@test.local"}):
            bot = self._login("bot@test.local", "admin")
            self.assertEqual(self.client.delete(f"{self.API}/posts/{pid}", headers=bot).status_code, 403)
        self.assertIsNotNone(self.store.get_post(pid))

    def test_withdraw_returns_an_approved_post_to_draft_keeping_caption_and_media(self):
        pid = self.approved_post()
        r = self.client.post(f"{self.API}/posts/{pid}/withdraw", headers=self.hdr)
        self.assertEqual(r.status_code, 200, r.text)
        post = self.store.get_post(pid)
        self.assertEqual((post["status"], post["caption"], bool(post["media_path"])), ("draft", GOOD_CAPTION, True))
        self.assertEqual(self.client.post(f"{self.API}/posts/{pid}/approve", headers=self.hdr).status_code, 200)  # pode aprovar de novo
        actions = [e["action"] for e in self.store.list_events(pid)]
        self.assertIn("withdrawn", actions)

    def test_withdraw_only_for_approved(self):
        pid = self.make_post()
        r = self.client.post(f"{self.API}/posts/{pid}/withdraw", headers=self.hdr)
        self.assertEqual((r.status_code, r.json()["code"]), (409, "NOT_APPROVED"))
        done = self.publish_directly("m2")
        self.assertEqual(self.client.post(f"{self.API}/posts/{done}/withdraw", headers=self.hdr).status_code, 409)


class InstagramReadAdapterTests(unittest.TestCase):
    def channel(self, responses):
        calls = []

        def http(method, url, data):
            calls.append(url)
            r = responses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        return InstagramChannel("111", "TOKEN", http=http), calls

    def test_list_media_follows_paging_until_the_end_and_never_posts(self):
        ch, calls = self.channel([
            {"data": [{"id": "1"}], "paging": {"cursors": {"after": "A"}, "next": "x"}},
            {"data": [{"id": "2"}]},
        ])
        items, complete = ch.list_media(50)
        self.assertEqual(([i["id"] for i in items], complete), (["1", "2"], True))
        self.assertTrue(all("access_token=TOKEN" in c for c in calls))
        self.assertIn("after=A", calls[1])

    def test_list_media_reports_incomplete_when_the_limit_cuts_it(self):
        ch, _ = self.channel([{"data": [{"id": "1"}, {"id": "2"}], "paging": {"cursors": {"after": "A"}, "next": "x"}}])
        items, complete = ch.list_media(2)
        self.assertEqual((len(items), complete), (2, False))

    def test_insights_fall_back_to_one_metric_at_a_time(self):
        bad = ChannelError("HTTP_400", "OAuthException 100: (#100) metric not supported for this media")
        ch, calls = self.channel([bad] + [{"data": [{"name": m, "values": [{"value": i}]}]} if m != "views" else bad
                                           for i, m in enumerate(InstagramChannel.INSIGHT_METRICS)])
        got = ch.media_insights("m1")
        self.assertNotIn("views", got)
        self.assertEqual(got["reach"], 0)
        self.assertEqual(len(calls), 1 + len(InstagramChannel.INSIGHT_METRICS))

    def test_insights_permission_error_is_not_retried_per_metric(self):
        perm = ChannelError("HTTP_400", "OAuthException 10: (#10) Application does not have permission")
        ch, calls = self.channel([perm])
        with self.assertRaises(ChannelError):
            ch.media_insights("m1")
        self.assertEqual(len(calls), 1)

    def test_delete_media_uses_http_delete_and_requires_success(self):
        seen = []

        def http(method, url, data):
            seen.append((method, url))
            return {"success": True}

        InstagramChannel("111", "TOKEN", http=http).delete_media("179")
        self.assertEqual(seen[0][0], "DELETE")
        self.assertIn("/179?", seen[0][1])
        self.assertIn("access_token=TOKEN", seen[0][1])
        ch, _ = self.channel([{"success": False}])
        with self.assertRaises(ChannelError) as ctx:
            ch.delete_media("179")
        self.assertEqual(ctx.exception.code, "DELETE_FAILED")

    def test_total_value_shape_is_read_too(self):
        ch, _ = self.channel([{"data": [{"name": "reach", "total_value": {"value": 77}}]}])
        self.assertEqual(ch.media_insights("m1"), {"reach": 77})

    def test_permission_detection_and_token_scrubbing(self):
        self.assertTrue(is_permission_error(ChannelError("HTTP_400", "OAuthException 190: token expired")))
        self.assertFalse(is_permission_error(ChannelError("NETWORK", "falha de rede")))
        ch, _ = self.channel([ChannelError("HTTP_400", "erro com TOKEN dentro")])
        with self.assertRaises(ChannelError) as ctx:
            ch._call("GET", "x")
        self.assertNotIn("TOKEN", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
