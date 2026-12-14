"""The carousel publishes in the order the composer shows it.

The page names its thumbnails in ``media_order``, in the order the user left
them. A thumbnail is named by its ``PostMedia`` id once the server has drawn it
as an attachment, and by its ``MediaAsset`` id when it was drawn as an upload
still waiting for its post — which it stays after the 30-second autosave has
created the post behind it. These pin that every way of saving, and every
request that draws the thumbnails again, keeps that order, down to what the
publisher hands the platform.

The ids each request sends are read from the thumbnails the server renders.
"""

from __future__ import annotations

import json
import re
from unittest.mock import MagicMock, patch

from django.urls import reverse

from apps.composer.models import PlatformPost, Post, PostMedia
from apps.composer.tests.test_media_picker_multiselect import MediaPickerTestCase
from apps.publisher.engine import PublishEngine
from apps.social_accounts.models import SocialAccount
from providers.instagram import InstagramProvider

THUMBNAIL = re.compile(r'class="media-thumb" data-media-id="([^"]+)"')
PENDING_INPUT = re.compile(r'name="pending_media_ids" value="([^"]+)"')


class MediaOrderTestCase(MediaPickerTestCase):
    def _url(self, name, **kwargs):
        return reverse(f"composer:{name}", kwargs={"workspace_id": self.workspace.id, **kwargs})

    def _assets(self, *names):
        return [self._asset(name) for name in names]

    def _saved_post(self, *names):
        post = Post.objects.create(workspace=self.workspace, author=self.user, caption="hi")
        for position, asset in enumerate(self._assets(*names)):
            PostMedia.objects.create(post=post, media_asset=asset, position=position)
        return post

    def _pick(self, assets, post=None):
        """Insert ``assets`` from the media picker: the new thumbnails' ids and pending inputs."""
        url = self._url("attach_media_batch_post", post_id=post.id) if post else self._url("attach_media_batch")
        response = self.client.post(url, {"media_asset_ids": [str(asset.id) for asset in assets]})
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        return THUMBNAIL.findall(html), PENDING_INPUT.findall(html)

    def _edit_page_thumbnails(self, post):
        return THUMBNAIL.findall(self.client.get(self._url("compose_edit", post_id=post.id)).content.decode())

    def _autosave(self, thumbnails, pending):
        response = self.client.post(
            self._url("autosave"),
            {"caption": "hi", "media_order": ",".join(thumbnails), "pending_media_ids": pending},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        return Post.objects.get(id=json.loads(response["HX-Trigger"])["autosaved"]["postId"])

    def _save(self, order, *, post=None, pending=(), action="save_draft"):
        url = self._url("save_post_edit", post_id=post.id) if post else self._url("save_post")
        data = {"action": action, "caption": "hi", "pending_media_ids": list(pending)}
        if order is not None:
            data["media_order"] = ",".join(order)
        response = self.client.post(url, data, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 204, response.content)
        return post or Post.objects.get(workspace=self.workspace)

    def _published_order(self, post):
        """Filenames in the order the publisher reads the attachments."""
        attachments = post.media_attachments.select_related("media_asset").order_by("position")
        return [attachment.media_asset.filename for attachment in attachments]


class SavedOrderTests(MediaOrderTestCase):
    def test_a_new_post_is_saved_in_the_order_dragged(self):
        thumbnails, pending = self._pick(self._assets("a.png", "b.png", "c.png"))

        post = self._save([thumbnails[2], thumbnails[0], thumbnails[1]], pending=pending)

        self.assertEqual(self._published_order(post), ["c.png", "a.png", "b.png"])

    def test_a_saved_post_is_saved_in_the_order_dragged(self):
        post = self._saved_post("a.png", "b.png", "c.png")
        thumbnails = self._edit_page_thumbnails(post)

        self._save([thumbnails[1], thumbnails[2], thumbnails[0]], post=post)

        self.assertEqual(self._published_order(post), ["b.png", "c.png", "a.png"])

    def test_a_drag_after_the_autosave_created_the_post_is_kept(self):
        thumbnails, pending = self._pick(self._assets("a.png", "b.png", "c.png"))
        post = self._autosave(thumbnails, pending)

        # The thumbnails on the page are the ones drawn before the autosave.
        self._save([thumbnails[2], thumbnails[0], thumbnails[1]], post=post, pending=pending)

        self.assertEqual(self._published_order(post), ["c.png", "a.png", "b.png"])

    def test_media_added_after_the_autosave_stays_where_it_is_shown(self):
        first, second, third = self._assets("a.png", "b.png", "c.png")
        thumbnails, pending = self._pick([first, second])
        post = self._autosave(thumbnails, pending)
        added, _ = self._pick([third], post=post)

        # Nothing was dragged: the page shows a, b, then the one just added.
        self._save(thumbnails + added, post=post, pending=pending)

        self.assertEqual(self._published_order(post), ["a.png", "b.png", "c.png"])

    def test_the_next_autosave_keeps_a_drag_made_after_the_first(self):
        thumbnails, pending = self._pick(self._assets("a.png", "b.png", "c.png"))
        post = self._autosave(thumbnails, pending)

        response = self.client.post(
            self._url("autosave_edit", post_id=post.id),
            {"caption": "hi", "media_order": ",".join(reversed(thumbnails)), "pending_media_ids": pending},
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._published_order(post), ["c.png", "b.png", "a.png"])

    def test_sending_a_saved_post_for_approval_saves_the_order_dragged(self):
        post = self._saved_post("a.png", "b.png", "c.png")
        thumbnails = self._edit_page_thumbnails(post)

        self._save(list(reversed(thumbnails)), post=post, action="submit_for_approval")

        self.assertEqual(self._published_order(post), ["c.png", "b.png", "a.png"])

    def test_sending_a_new_post_for_approval_attaches_its_media_in_the_order_dragged(self):
        thumbnails, pending = self._pick(self._assets("a.png", "b.png", "c.png"))

        post = self._save([thumbnails[2], thumbnails[0], thumbnails[1]], pending=pending, action="submit_for_approval")

        self.assertEqual(self._published_order(post), ["c.png", "a.png", "b.png"])

    def test_an_upload_claimed_after_a_removal_takes_a_position_of_its_own(self):
        post = self._saved_post("a.png", "b.png", "c.png")
        post.media_attachments.get(media_asset__filename="b.png").delete()
        _, pending = self._pick(self._assets("d.png"))

        # No media_order: positions alone have to tell the attachments apart.
        self._save(None, post=post, pending=pending)

        positions = list(post.media_attachments.values_list("position", flat=True))
        self.assertEqual(len(positions), len(set(positions)))
        self.assertEqual(self._published_order(post), ["a.png", "c.png", "d.png"])


class RedrawnThumbnailsTests(MediaOrderTestCase):
    """A removal draws the thumbnails again: as the user had arranged them."""

    def test_removing_an_attachment_keeps_the_order_dragged(self):
        post = self._saved_post("a.png", "b.png", "c.png", "d.png")
        thumbnails = self._edit_page_thumbnails(post)
        dragged = [thumbnails[2], thumbnails[0], thumbnails[1], thumbnails[3]]

        response = self.client.post(
            self._url("remove_media", post_id=post.id, media_id=thumbnails[3]), {"media_order": ",".join(dragged)}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(THUMBNAIL.findall(response.content.decode()), dragged[:3])
        self.assertEqual(self._published_order(post), ["c.png", "a.png", "b.png"])

    def test_removing_an_upload_keeps_the_order_dragged(self):
        thumbnails, pending = self._pick(self._assets("a.png", "b.png", "c.png", "d.png"))
        dragged = [thumbnails[2], thumbnails[0], thumbnails[1], thumbnails[3]]

        response = self.client.post(
            self._url("remove_pending_media", asset_id=thumbnails[3]), {"media_order": ",".join(dragged)}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(THUMBNAIL.findall(response.content.decode()), dragged[:3])
        post = self._save(dragged[:3], pending=pending[:3])
        self.assertEqual(self._published_order(post), ["c.png", "a.png", "b.png"])

    def test_removing_an_upload_keeps_the_others_in_the_order_they_were_added(self):
        thumbnails, _ = self._pick(self._assets("a.png", "b.png", "c.png"))

        response = self.client.post(self._url("remove_pending_media", asset_id=thumbnails[2]))

        self.assertEqual(THUMBNAIL.findall(response.content.decode()), thumbnails[:2])


class PublishedOrderTests(MediaOrderTestCase):
    """From the order saved by the composer to the requests Instagram receives."""

    def test_the_carousel_reaches_instagram_in_the_order_dragged(self):
        post = self._saved_post("a.png", "b.png", "c.png")
        account = SocialAccount.objects.create(
            workspace=self.workspace,
            platform="instagram",
            account_platform_id="ig-1",
            account_name="Instagram",
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )
        platform_post = PlatformPost.objects.create(post=post, social_account=account)
        thumbnails = self._edit_page_thumbnails(post)
        self._save([thumbnails[2], thumbnails[0], thumbnails[1]], post=post)

        sent = []

        def graph_api(method, url, **kwargs):
            if method == "GET":
                return MagicMock(json=MagicMock(return_value={"status_code": "FINISHED"}))
            sent.append(kwargs["json"])
            return MagicMock(json=MagicMock(return_value={"id": f"container-{len(sent)}"}))

        credentials = {"client_id": "id", "client_secret": "secret"}
        with (
            patch("apps.publisher.engine._resolve_publish_credentials", return_value=credentials),
            patch.object(InstagramProvider, "_request", side_effect=graph_api),
        ):
            result = PublishEngine()._dispatch_to_provider(platform_post)

        self.assertTrue(result["success"])
        images = [payload["image_url"].rsplit("/", 1)[-1] for payload in sent if "image_url" in payload]
        self.assertEqual(images, ["c.png", "a.png", "b.png"])
        carousel = next(payload for payload in sent if payload.get("media_type") == "CAROUSEL")
        self.assertEqual(carousel["children"], "container-1,container-2,container-3")
