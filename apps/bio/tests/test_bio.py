"""The link-in-bio page: who may edit it, what the public address shows and what is counted."""

import json
from datetime import timedelta
from urllib.parse import quote

import pytest
from django.test import override_settings
from django.urls import reverse

from apps.bio import blocks, services
from apps.bio.layouts import LAYOUTS
from apps.bio.models import BioBlock, BioEvent, BioPage
from apps.media_library.models import MediaAsset
from apps.members.models import WorkspaceMembership
from apps.workspaces.models import Workspace

BROWSER = {"HTTP_USER_AGENT": "Mozilla/5.0 (iPhone) Safari/604.1"}


@pytest.fixture
def workspace(db, organization):
    return Workspace.objects.create(name="Padaria Ana", organization=organization)


@pytest.fixture
def other_workspace(db, organization):
    return Workspace.objects.create(name="Outra Marca", organization=organization)


def _member(client, user, workspace, role):
    WorkspaceMembership.objects.create(user=user, workspace=workspace, workspace_role=role)
    client.force_login(user)
    return client


@pytest.fixture
def owner(client, workspace, org_owner, user):
    return _member(client, user, workspace, WorkspaceMembership.WorkspaceRole.OWNER)


def _post(client, name, workspace, payload=None, **kwargs):
    url = reverse(f"bio:{name}", kwargs={"workspace_id": workspace.id, **kwargs})
    return client.post(url, data=json.dumps(payload or {}), content_type="application/json")


@pytest.fixture
def published(workspace):
    page = services.page_for(workspace)
    page.is_published = True
    page.save()
    return page


@pytest.mark.django_db
class TestEditorAccess:
    def test_opening_the_editor_creates_the_page_with_a_suggested_address(self, owner, workspace):
        response = owner.get(reverse("bio:editor", kwargs={"workspace_id": workspace.id}))
        assert response.status_code == 200
        page = BioPage.objects.get(workspace=workspace)
        assert page.slug == "padaria-ana"
        assert page.is_published is False

    @pytest.mark.parametrize("name", ["overview", "editor", "preview"])
    def test_a_viewer_cannot_open_it(self, client, workspace, org_owner, user, name):
        _member(client, user, workspace, WorkspaceMembership.WorkspaceRole.VIEWER)
        assert client.get(reverse(f"bio:{name}", kwargs={"workspace_id": workspace.id})).status_code == 403

    def test_a_viewer_cannot_change_it(self, client, workspace, org_owner, user):
        _member(client, user, workspace, WorkspaceMembership.WorkspaceRole.VIEWER)
        assert _post(client, "save", workspace, {"is_published": True}).status_code == 403
        assert _post(client, "block_add", workspace, {"type": "link"}).status_code == 403

    def test_a_block_of_another_brand_is_not_reachable(self, owner, workspace, other_workspace):
        foreign = services.add_block(services.page_for(other_workspace), "link")
        assert _post(owner, "block_update", workspace, {"is_enabled": False}, block_id=foreign.id).status_code == 404
        assert _post(owner, "block_delete", workspace, block_id=foreign.id).status_code == 404
        foreign.refresh_from_db()
        assert foreign.is_enabled is True

    def test_reordering_refuses_ids_that_are_not_the_pages_blocks(self, owner, workspace, other_workspace):
        own = services.add_block(services.page_for(workspace), "link")
        foreign = services.add_block(services.page_for(other_workspace), "link")
        response = _post(owner, "block_order", workspace, {"ids": [str(own.id), str(foreign.id)]})
        assert response.status_code == 409


def _overview(client, workspace, **params):
    return client.get(reverse("bio:overview", kwargs={"workspace_id": workspace.id}), params)


@pytest.mark.django_db
class TestStatistics:
    def _event(self, page, kind, *, block=None, target="", visitor="a", days_ago=0):
        from django.utils import timezone

        event = BioEvent.objects.create(page=page, type=kind, block=block, target=target, visitor_hash=visitor)
        BioEvent.objects.filter(pk=event.pk).update(created_at=timezone.now() - timedelta(days=days_ago))

    def test_link_in_bio_opens_on_the_numbers_with_the_way_into_the_editor(self, owner, workspace):
        response = _overview(owner, workspace)
        assert response.status_code == 200
        body = response.content.decode()
        assert reverse("bio:editor", kwargs={"workspace_id": workspace.id}) in body
        assert 'id="bio-slug"' in body
        editor = owner.get(reverse("bio:editor", kwargs={"workspace_id": workspace.id})).content.decode()
        assert 'id="bio-slug"' not in editor

    def test_the_numbers_are_the_pages_own_within_the_period(self, published, other_workspace):
        button = services.add_block(published, "link", {"label": "Catálogo", "url": "loja.com"})
        services.add_block(published, "link", {"label": "Blog", "url": "blog.com"})
        services.add_block(published, "text", {"text": "Aberto das 8h às 18h"})
        social = services.add_block(published, "social")
        for visitor in ("a", "a", "b"):
            self._event(published, BioEvent.Type.VIEW, visitor=visitor)
        self._event(published, BioEvent.Type.VIEW, visitor="c", days_ago=20)
        self._event(published, BioEvent.Type.CLICK, block=button, target="link")
        self._event(published, BioEvent.Type.CLICK, block=button, target="link", days_ago=3)
        self._event(published, BioEvent.Type.CLICK, block=social, target="social:instagram")
        self._event(published, BioEvent.Type.CLICK, target="link")
        foreign = services.page_for(other_workspace)
        self._event(foreign, BioEvent.Type.VIEW, visitor="z")
        self._event(foreign, BioEvent.Type.CLICK, target="social:tiktok")

        week = services.overview(published, 7)
        assert (week["views"], week["visitors"], week["clicks"], week["click_rate"]) == (3, 2, 4, 133)
        assert len(week["series"]["days"]) == 7
        assert sum(week["series"]["views"]) == 3 and sum(week["series"]["clicks"]) == 4
        assert week["series"]["views"][-1] == 3 and week["series"]["clicks"][-4] == 1
        # The most clicked first, the unclicked after, the removed blocks' clicks last.
        assert [(row["title"], row["clicks"], row["share"]) for row in week["blocks"][:3]] == [
            ("Catálogo", 2, 50),
            (services.block_title(social), 1, 25),
            ("Blog", 0, 0),
        ]
        assert (week["blocks"][3]["clicks"], week["blocks"][3]["share"]) == (1, 25) and len(week["blocks"]) == 4
        assert [(network["label"], network["clicks"]) for network in week["networks"]] == [("Instagram", 1)]
        assert services.overview(published, 30)["views"] == 4

    def test_an_unknown_period_falls_back_to_the_usual_one(self, owner, workspace):
        for days in ("abc", "5", "100000"):
            assert _overview(owner, workspace, days=days).context["numbers"]["days"] == services.STATS_DAYS
        assert _overview(owner, workspace, days="90").context["numbers"]["days"] == 90


@pytest.mark.django_db
class TestAddress:
    def test_an_address_in_use_by_another_brand_is_refused(self, owner, workspace, other_workspace):
        taken = services.page_for(other_workspace)
        response = _post(owner, "save", workspace, {"slug": taken.slug.upper()})
        assert response.status_code == 400
        assert BioPage.objects.get(workspace=workspace).slug != taken.slug

    @pytest.mark.parametrize("slug", ["admin", "ab", "com espaço", "-borda", "a" * 31, "ponto.final"])
    def test_reserved_and_malformed_addresses_are_refused(self, owner, workspace, slug):
        assert _post(owner, "save", workspace, {"slug": slug}).status_code == 400

    def test_a_free_address_is_stored_in_lower_case(self, owner, workspace):
        response = _post(owner, "save", workspace, {"slug": "Padaria_Ana-2"})
        assert response.status_code == 200
        assert response.json()["page"]["public_url"].endswith("/padaria_ana-2")

    def test_two_brands_with_the_same_name_get_different_addresses(self, workspace, organization):
        twin = Workspace.objects.create(name="Padaria Ana", organization=organization)
        assert services.page_for(workspace).slug == "padaria-ana"
        assert services.page_for(twin).slug == "padaria-ana-2"


@pytest.mark.django_db
class TestLinks:
    @pytest.mark.parametrize(
        ("typed", "stored"),
        [
            ("example.com/loja", "https://example.com/loja"),
            ("http://example.com", "http://example.com"),
            ("mailto:oi@example.com", "mailto:oi@example.com"),
            ("tel:+5543999998888", "tel:+5543999998888"),
            ("localhost:8000/x", "https://localhost:8000/x"),
        ],
    )
    def test_a_destination_is_normalised(self, typed, stored):
        assert services.normalize_url(typed) == stored

    @pytest.mark.parametrize(
        "typed", ["javascript:alert(1)", "data:text/html,<b>x</b>", "vbscript:x", 'https://a.com/"><script>']
    )
    def test_a_destination_that_would_run_in_the_page_is_refused(self, owner, workspace, typed):
        block = services.add_block(services.page_for(workspace), "link")
        response = _post(owner, "block_update", workspace, {"settings": {"url": typed}}, block_id=block.id)
        assert response.status_code == 400
        block.refresh_from_db()
        assert block.settings["url"] == ""

    def test_a_stored_destination_is_checked_again_when_drawn(self, workspace, published):
        BioBlock.objects.create(page=published, type="link", settings={"label": "Oi", "url": "javascript:alert(1)"})
        assert services.render_context(published)["blocks"] == []

    @pytest.mark.parametrize(
        ("network", "value", "url"),
        [
            ("instagram", "@padaria.ana", "https://instagram.com/padaria.ana"),
            ("whatsapp", "+55 (43) 99999-8888", "https://wa.me/5543999998888"),
            ("email", "oi@example.com", "mailto:oi@example.com"),
            ("email", "javascript:alert(1)", ""),
            ("instagram", "https://instagram.com/x", "https://instagram.com/x"),
            ("instagram", 'x"><script>', "https://instagram.com/x%22%3E%3Cscript%3E"),
            ("orkut", "ana", ""),
        ],
    )
    def test_a_network_handle_becomes_its_link(self, network, value, url):
        assert services.social_url(network, value) == url

    def test_a_theme_keeps_only_values_that_pass_their_check(self, owner, workspace):
        payload = {
            "theme": {"button_color": "red;} body{display:none", "page_color": "#00ff00", "radius": 999, "font": "x"}
        }
        response = _post(owner, "save", workspace, payload)
        assert response.status_code == 200
        assert BioPage.objects.get(workspace=workspace).theme == {"page_color": "#00FF00"}


@pytest.mark.django_db
class TestPublicPage:
    def _url(self, page):
        return reverse("bio_public:page", kwargs={"slug": page.slug})

    def test_an_unpublished_page_is_not_found(self, client, workspace):
        page = services.page_for(workspace)
        assert client.get(self._url(page), **BROWSER).status_code == 404

    def test_an_archived_brand_takes_its_page_down(self, client, workspace, published):
        workspace.is_archived = True
        workspace.save()
        assert client.get(self._url(published), **BROWSER).status_code == 404

    def test_a_published_page_shows_only_what_a_visitor_can_use(self, client, published):
        BioBlock.objects.create(
            page=published, type="link", position=0, settings={"label": "Cardápio", "url": "https://example.com/c"}
        )
        BioBlock.objects.create(
            page=published,
            type="link",
            position=1,
            is_enabled=False,
            settings={"label": "Escondido", "url": "https://example.com/e"},
        )
        BioBlock.objects.create(page=published, type="link", position=2, settings={"label": "Sem destino", "url": ""})
        response = client.get(self._url(published), **BROWSER)
        body = response.content.decode()
        assert response.status_code == 200
        assert "Cardápio" in body and "https://example.com/c" in body
        assert "Escondido" not in body and "Sem destino" not in body

    def test_text_typed_by_the_brand_is_escaped(self, client, published):
        published.title = "<script>alert(1)</script>"
        published.save()
        body = client.get(self._url(published), **BROWSER).content.decode()
        assert "<script>alert(1)</script>" not in body
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body

    def test_a_visit_is_counted_and_a_crawler_is_not(self, client, published):
        client.get(self._url(published), **BROWSER)
        client.get(self._url(published), HTTP_USER_AGENT="Googlebot/2.1")
        client.get(self._url(published))
        assert BioEvent.objects.filter(page=published, type="view").count() == 1

    def test_a_click_is_counted_only_for_a_block_of_that_page(self, client, published, other_workspace):
        own = BioBlock.objects.create(page=published, type="social", settings={"items": []})
        foreign = services.add_block(services.page_for(other_workspace), "link")
        url = reverse("bio_public:click", kwargs={"slug": published.slug})
        assert client.post(url, {"block": str(own.id), "network": "instagram"}, **BROWSER).status_code == 204
        assert client.post(url, {"block": str(own.id), "network": "<b>"}, **BROWSER).status_code == 204
        assert client.post(url, {"block": str(foreign.id)}, **BROWSER).status_code == 204
        assert client.post(url, {"block": "not-an-id"}, **BROWSER).status_code == 204
        assert list(BioEvent.objects.filter(type="click").order_by("id").values_list("block_id", "target")) == [
            (own.id, "social:instagram"),
            (own.id, "social"),
        ]

    def test_the_preview_draws_the_unpublished_page_without_counting(self, owner, workspace):
        response = owner.get(reverse("bio:preview", kwargs={"workspace_id": workspace.id}), **BROWSER)
        assert response.status_code == 200
        assert response["X-Frame-Options"] == "SAMEORIGIN"
        assert BioEvent.objects.count() == 0


@pytest.mark.django_db
class TestOwnHost:
    @override_settings(BIO_PAGE_HOST="segue.test", BIO_PAGE_URL="https://segue.test")
    def test_the_bio_host_serves_pages_at_its_root_and_nothing_of_the_app(self, client, published):
        response = client.get(f"/{published.slug}", HTTP_HOST="segue.test", **BROWSER)
        assert response.status_code == 200
        assert f"https://segue.test/{published.slug}" in response.content.decode()
        assert client.get("/accounts/login/", HTTP_HOST="segue.test").status_code == 404
        assert client.get("/admin/", HTTP_HOST="segue.test").status_code == 404

    @override_settings(BIO_PAGE_HOST="segue.test", BIO_PAGE_URL="https://segue.test")
    def test_the_apps_own_host_keeps_its_routes(self, client):
        assert client.get("/accounts/login/").status_code == 200


def _asset(workspace, media_type=MediaAsset.MediaType.IMAGE, name="foto.png"):
    """A file of ``workspace``'s gallery."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    return MediaAsset.objects.create(
        organization=workspace.organization,
        workspace=workspace,
        file=SimpleUploadedFile(name, b"x"),
        filename=name,
        media_type=media_type,
    )


def _pick(client, workspace, block, *assets, **fields):
    """Hand gallery files to a block, as the editor does with what the gallery window returns."""
    url = reverse("bio:block_image", kwargs={"workspace_id": workspace.id, "block_id": block.id})
    return client.post(url, data={"asset": [str(asset.id) for asset in assets], **fields})


@pytest.mark.django_db
class TestEmbeds:
    @pytest.mark.parametrize(
        "typed",
        [
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10",
            "youtu.be/dQw4w9WgXcQ",
            "https://youtube.com/shorts/dQw4w9WgXcQ",
            "https://www.youtube.com/live/dQw4w9WgXcQ?feature=share",
        ],
    )
    def test_a_youtube_link_gives_its_video(self, typed):
        assert blocks.youtube_id(typed) == "dQw4w9WgXcQ"

    @pytest.mark.parametrize(
        "typed",
        [
            "https://evil.example/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=short",
            'https://youtu.be/"><script>x',
            "",
        ],
    )
    def test_anything_else_gives_no_video(self, typed):
        assert blocks.youtube_id(typed) == ""

    @pytest.mark.parametrize(
        "typed,embed",
        [
            (
                "https://open.spotify.com/intl-pt/track/4cOdK2wGLETKBW3PvgPWqT?si=abc",
                "https://open.spotify.com/embed/track/4cOdK2wGLETKBW3PvgPWqT",
            ),
            (
                "open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M",
                "https://open.spotify.com/embed/playlist/37i9dQZF1DXcBWIGoYBM5M",
            ),
            ("https://www.deezer.com/br/album/302127", "https://widget.deezer.com/widget/auto/album/302127"),
        ],
    )
    def test_a_music_link_gives_a_player_built_here(self, typed, embed):
        assert blocks.music_embed(typed)["embed"] == embed

    @pytest.mark.parametrize(
        "typed",
        ["https://evil.example/track/123", "https://open.spotify.com/user/123", "https://open.spotify.com/track/../x"],
    )
    def test_another_address_gives_no_player(self, typed):
        assert blocks.music_embed(typed) == {}

    def test_the_page_draws_only_players_it_recognises(self, client, published):
        services.add_block(published, "video", {"url": "https://youtu.be/dQw4w9WgXcQ"})
        with pytest.raises(services.BioError):
            services.add_block(published, "music", {"url": "https://evil.example/track/1"})
        # Even when the stored value is not one of ours, the page does not use it.
        BioBlock.objects.create(page=published, type="music", settings={"url": "https://evil.example/track/1"})
        body = client.get(reverse("bio_public:page", kwargs={"slug": published.slug}), **BROWSER).content.decode()
        assert "dQw4w9WgXcQ" in body
        assert "evil.example" not in body


@pytest.mark.django_db
class TestPictures:
    def test_a_save_cannot_point_a_block_at_a_file(self, owner, workspace):
        block = services.add_block(services.page_for(workspace), "image")
        response = _post(
            owner, "block_update", workspace, {"settings": {"image": "media/secret.pdf"}}, block_id=block.id
        )
        assert response.status_code == 200
        block.refresh_from_db()
        assert block.settings["image"] == ""

    def test_a_picture_is_a_gallery_file_chosen_replaced_and_removed(self, owner, workspace):
        block = services.add_block(services.page_for(workspace), "image")
        first, second = _asset(workspace), _asset(workspace)
        response = _pick(owner, workspace, block, first)
        assert response.status_code == 200
        assert response.json()["block"]["images"] == {str(first.id): first.file.url}

        _pick(owner, workspace, block, second)
        block.refresh_from_db()
        assert block.settings["image"] == str(second.id)

        _pick(owner, workspace, block, remove="1")
        block.refresh_from_db()
        assert block.settings["image"] == ""
        assert MediaAsset.objects.filter(pk__in=[first.pk, second.pk]).count() == 2

    def test_only_an_image_of_the_brands_gallery_is_accepted(self, owner, workspace, other_workspace):
        block = services.add_block(services.page_for(workspace), "image")
        video = _asset(workspace, MediaAsset.MediaType.VIDEO, "clipe.mp4")
        foreign = _asset(other_workspace)
        for refused in (video, foreign):
            assert _pick(owner, workspace, block, refused).status_code == 400
        assert _pick(owner, workspace, block).status_code == 400
        assert _pick(owner, workspace, services.add_block(block.page, "link"), _asset(workspace)).status_code == 400
        block.refresh_from_db()
        assert block.settings["image"] == ""

    def test_a_picture_shared_with_every_brand_of_the_organization_is_accepted(self, owner, workspace):
        shared = MediaAsset.objects.create(
            organization=workspace.organization,
            filename="logo.png",
            media_type=MediaAsset.MediaType.IMAGE,
            file="media_library/logo.png",
        )
        block = services.add_block(services.page_for(workspace), "image")
        assert _pick(owner, workspace, block, shared).status_code == 200

    def test_a_picture_deleted_from_the_gallery_leaves_the_page(self, client, owner, workspace, published):
        block = services.add_block(published, "product", {"name": "Camisa"})
        asset = _asset(workspace)
        _pick(owner, workspace, block, asset)
        address = asset.file.url
        assert address in client.get(f"/bio/{published.slug}").content.decode()
        asset.delete()
        body = client.get(f"/bio/{published.slug}").content.decode()
        assert address not in body and "Camisa" in body

    def test_a_gallery_takes_several_files_at_once_up_to_its_limit(self, owner, workspace):
        block = services.add_block(services.page_for(workspace), "gallery")
        assets = [_asset(workspace) for _ in range(blocks.MAX_GALLERY_ITEMS)]
        assert _pick(owner, workspace, block, *assets[:3]).status_code == 200
        block.refresh_from_db()
        assert [item["image"] for item in block.settings["items"]] == [str(asset.id) for asset in assets[:3]]
        assert _pick(owner, workspace, block, *assets[:6]).status_code == 400

        replaced = block.settings["items"][0]["id"]
        _pick(owner, workspace, block, assets[7], item=replaced)
        block.refresh_from_db()
        assert block.settings["items"][0] == {"id": replaced, "image": str(assets[7].id), "url": ""}
        assert len(block.settings["items"]) == 3

    def test_a_gallery_save_keeps_the_chosen_files_and_drops_unknown_ones(self, owner, workspace):
        block = services.add_block(services.page_for(workspace), "gallery")
        _pick(owner, workspace, block, _asset(workspace), _asset(workspace))
        block.refresh_from_db()
        _first, second = block.settings["items"]

        items = [
            {"id": second["id"], "image": str(_asset(workspace).id), "url": "loja.com"},
            {"id": "made-up", "image": str(_asset(workspace).id), "url": ""},
        ]
        _post(owner, "block_update", workspace, {"settings": {"items": items}}, block_id=block.id)
        block.refresh_from_db()
        assert block.settings["items"] == [{"id": second["id"], "image": second["image"], "url": "https://loja.com"}]

    def test_a_picture_of_another_brands_block_is_not_reachable(self, owner, workspace, other_workspace):
        foreign = services.add_block(services.page_for(other_workspace), "image")
        assert _pick(owner, workspace, foreign, _asset(workspace)).status_code == 404

    def test_the_pages_picture_is_a_gallery_image_of_the_brand(
        self, client, owner, workspace, other_workspace, published
    ):
        url = reverse("bio:avatar", kwargs={"workspace_id": workspace.id})
        assert owner.post(url, data={"asset": str(_asset(other_workspace).id)}).status_code == 400
        assert owner.post(url, data={"asset": "not-an-id"}).status_code == 400
        assert owner.post(url, data={}).status_code == 400

        asset = _asset(workspace)
        state = owner.post(url, data={"asset": str(asset.id)}).json()["page"]
        assert state["avatar_url"] == asset.file.url and state["has_own_avatar"]
        assert asset.file.url in client.get(f"/bio/{published.slug}").content.decode()

        assert not owner.post(url, data={"remove": "1"}).json()["page"]["has_own_avatar"]

    def test_pictures_are_sent_to_one_folder_of_the_brands_gallery(self, owner, workspace):
        folder = services.media_folder(workspace)
        assert folder.workspace_id == workspace.id and folder.parent_folder_id is None
        assert services.media_folder(workspace).id == folder.id
        body = owner.get(reverse("bio:editor", kwargs={"workspace_id": workspace.id})).content.decode()
        assert f"folder={folder.id}" in body


@pytest.mark.django_db
class TestTopOfThePage:
    def _body(self, client, page):
        return client.get(f"/bio/{page.slug}").content.decode()

    def test_a_page_starts_with_its_round_picture_name_and_description(self, client, published):
        published.headline = "Pães todo dia"
        published.save()
        body = self._body(client, published)
        assert 'class="bio-header is-circle is-medium is-center"' in body
        assert 'class="bio-title"' in body and "Pães todo dia" in body

    def test_only_known_options_are_kept(self, owner, workspace):
        attack = {"photo": 'cover" onload="alert(1)', "size": "huge", "align": "left", "visible": "no", "other": 1}
        state = _post(owner, "save", workspace, {"header": attack}).json()["page"]["header"]
        assert state == {
            "photo": "circle",
            "size": "medium",
            "align": "left",
            "visible": True,
            "show_title": True,
            "show_headline": True,
            "share": True,
            "subscribe": False,
        }
        state = _post(owner, "save", workspace, {"header": {"photo": "cover"}}).json()["page"]["header"]
        assert (state["photo"], state["align"]) == ("cover", "left")

    def test_a_hidden_top_leaves_the_page_but_stays_in_the_editor(self, client, owner, workspace, published):
        _post(owner, "save", workspace, {"header": {"visible": False}})
        assert 'class="bio-header' not in self._body(client, published)
        preview = owner.get(reverse("bio:preview", kwargs={"workspace_id": workspace.id})).content.decode()
        assert 'data-bio-section="header"' in preview and "is-hidden-block" in preview

    def test_name_and_description_can_be_left_out(self, client, owner, workspace, published):
        published.headline = "Pães todo dia"
        published.save()
        _post(owner, "save", workspace, {"header": {"show_title": False, "show_headline": False}})
        body = self._body(client, published)
        assert 'class="bio-title"' not in body and "Pães todo dia</p>" not in body

    def test_the_picture_can_be_a_cover_or_the_whole_pages_background(self, client, owner, workspace, published):
        asset = _asset(workspace)
        owner.post(reverse("bio:avatar", kwargs={"workspace_id": workspace.id}), data={"asset": str(asset.id)})
        _post(owner, "save", workspace, {"header": {"photo": "cover"}})
        body = self._body(client, published)
        assert f'<img class="bio-cover" src="{asset.file.url}"' in body and "has-photo" not in body.split("</style>")[1]

        _post(owner, "save", workspace, {"header": {"photo": "background"}})
        body = self._body(client, published).split("</style>")[1]
        top = body.split("</header>")[0]
        assert "has-photo" in body and f'url("{asset.file.url}")' in body
        assert 'class="bio-avatar"' not in top and 'class="bio-cover"' not in top

        _post(owner, "save", workspace, {"header": {"photo": "none"}})
        assert asset.file.url not in self._body(client, published).split("<main")[1].split("</header>")[0]

    def test_another_look_keeps_the_top_as_it_was_set(self, owner, workspace):
        _post(owner, "save", workspace, {"header": {"photo": "square"}})
        state = _post(owner, "save", workspace, {"template": "midnight"}).json()["page"]
        assert state["header"]["photo"] == "square"


@pytest.mark.django_db
class TestShareAndSubscribe:
    def _subscribe(self, client, page, **data):
        return client.post(f"/bio/{page.slug}/subscribe", data=data)

    def test_a_page_offers_its_share_window_and_no_subscription_until_asked(self, client, owner, workspace, published):
        body = client.get(f"/bio/{published.slug}").content.decode()
        assert 'id="bio-share"' in body and 'id="bio-subscribe"' not in body
        address = quote(services.public_url(published), safe="")
        assert f"https://wa.me/?text=Padaria%20Ana%20{address}" in body
        assert f"https://www.facebook.com/sharer/sharer.php?u={address}" in body

        _post(owner, "save", workspace, {"header": {"share": False, "subscribe": True}})
        body = client.get(f"/bio/{published.slug}").content.decode()
        assert 'id="bio-share"' not in body and 'id="bio-subscribe"' in body

    def test_who_subscribes_becomes_a_contact_of_the_brand(self, client, owner, workspace, published):
        from apps.contacts.models import Contact

        assert self._subscribe(client, published, name="Ana", email="ana@example.com").status_code == 404
        _post(owner, "save", workspace, {"header": {"subscribe": True}})
        assert self._subscribe(client, published, name="Ana", email="not-an-email").status_code == 400
        assert self._subscribe(client, published, name="", email="ana@example.com").status_code == 400
        assert self._subscribe(client, published, name="Ana", email="ana@example.com").status_code == 200
        assert self._subscribe(client, published, name="Ana de novo", email="ana@example.com").status_code == 200
        contact = Contact.objects.get(workspace=workspace)
        assert contact.name == "Ana" and contact.tags == [services.FORM_CONTACT_TAG, services.SUBSCRIBER_TAG]

    def test_a_script_filling_the_hidden_field_subscribes_no_one(self, client, owner, workspace, published):
        from apps.contacts.models import Contact

        _post(owner, "save", workspace, {"header": {"subscribe": True}})
        response = self._subscribe(client, published, name="Bot", email="bot@example.com", website="x")
        assert response.status_code == 200 and not Contact.objects.filter(workspace=workspace).exists()

    def test_an_unpublished_page_takes_no_subscription(self, client, owner, workspace):
        page = services.page_for(workspace)
        _post(owner, "save", workspace, {"header": {"subscribe": True}})
        assert self._subscribe(client, page, name="Ana", email="ana@example.com").status_code == 404


@pytest.mark.django_db
class TestLayouts:
    def test_a_structure_is_added_after_what_the_page_has(self, owner, workspace):
        page = services.page_for(workspace)
        kept = services.add_block(page, "link", {"label": "Site", "url": "padaria.com"})
        response = _post(owner, "layout_apply", workspace, {"key": "store"})
        assert response.status_code == 200
        rows = list(page.blocks.all())
        assert rows[0].id == kept.id
        assert [row.type for row in rows[1:]] == [kind for kind, _settings in LAYOUTS["store"]["blocks"]]
        assert [state["id"] for state in response.json()["blocks"]] == [str(row.id) for row in rows[1:]]

    def test_an_unknown_structure_and_a_full_page_are_refused(self, owner, workspace, monkeypatch):
        assert _post(owner, "layout_apply", workspace, {"key": "nope"}).status_code == 400
        monkeypatch.setattr(services, "MAX_BLOCKS", 2)
        assert _post(owner, "layout_apply", workspace, {"key": "store"}).status_code == 400
        assert not services.page_for(workspace).blocks.exists()

    def test_a_viewer_cannot_apply_one(self, client, workspace, org_owner, user):
        _member(client, user, workspace, WorkspaceMembership.WorkspaceRole.VIEWER)
        assert _post(client, "layout_apply", workspace, {"key": "store"}).status_code == 403


@pytest.mark.django_db
class TestContactForm:
    def _send(self, client, page, block, **fields):
        url = reverse("bio_public:contact", kwargs={"slug": page.slug})
        return client.post(url, data={"block": str(block.id), **fields}, **BROWSER)

    def test_a_filled_form_becomes_a_lead_of_that_brand_only(self, client, published, other_workspace):
        from apps.contacts.models import Contact

        block = services.add_block(published, "form")
        response = self._send(client, published, block, name="Ana", email="Ana@Example.com", phone="(11) 98888-7777")
        assert response.status_code == 200
        contact = Contact.objects.get()
        assert contact.workspace_id == published.workspace_id
        assert contact.status == Contact.Status.LEAD
        assert contact.tags == [services.FORM_CONTACT_TAG]
        assert sorted(contact.channels.values_list("kind", flat=True)) == ["email", "phone"]

        assert self._send(client, published, block, name="Ana de novo", email="ana@example.com", phone="11988887777")
        assert Contact.objects.count() == 1

    def test_what_is_missing_is_said_and_nothing_is_kept(self, client, published):
        from apps.contacts.models import Contact

        block = services.add_block(published, "form", {"ask": "email"})
        assert self._send(client, published, block, name="", email="ana@example.com").status_code == 400
        assert self._send(client, published, block, name="Ana", email="not-an-email").status_code == 400
        assert not Contact.objects.exists()

    def test_a_script_that_fills_the_hidden_field_is_ignored(self, client, published):
        from apps.contacts.models import Contact

        block = services.add_block(published, "form")
        response = self._send(client, published, block, name="Bot", email="bot@example.com", website="http://spam")
        assert response.json() == {"ok": True}
        assert not Contact.objects.exists()

    def test_only_a_form_shown_on_that_page_receives(self, client, published, other_workspace):
        other = services.page_for(other_workspace)
        foreign = services.add_block(other, "form")
        hidden = services.add_block(published, "form")
        services.update_block(hidden, is_enabled=False)
        link = services.add_block(published, "link")
        for block in (foreign, hidden, link):
            assert self._send(client, published, block, name="Ana", email="ana@example.com").status_code == 404


@pytest.mark.django_db
class TestLatestPosts:
    def _published_post(self, workspace, user):
        from django.utils import timezone

        from apps.composer.models import PlatformPost, Post
        from apps.social_accounts.models import SocialAccount

        account = SocialAccount.objects.create(
            workspace=workspace,
            platform="linkedin_personal",
            account_platform_id=f"li-{workspace.id}",
            account_name="LinkedIn",
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )
        post = Post.objects.create(workspace=workspace, author=user, caption="Pão quentinho")
        return PlatformPost.objects.create(
            post=post,
            social_account=account,
            status=PlatformPost.Status.PUBLISHED,
            platform_post_id="urn:1",
            published_at=timezone.now(),
        )

    def _open(self, client, page, row):
        return client.get(reverse("bio_public:post", kwargs={"slug": page.slug, "platform_post_id": row.id}), **BROWSER)

    def test_a_post_opens_only_for_its_brand_while_the_block_is_shown(
        self, client, published, other_workspace, user, monkeypatch
    ):
        from django.core.cache import cache

        cache.clear()
        monkeypatch.setattr(
            "apps.composer.services.fetch_post_permalink", lambda row: f"https://network.example/{row.id}"
        )
        mine = self._published_post(published.workspace, user)
        foreign = self._published_post(other_workspace, user)
        page_url = reverse("bio_public:page", kwargs={"slug": published.slug})

        assert self._open(client, published, mine)["Location"].rstrip("/") == page_url.rstrip("/")

        services.add_block(published, "posts")
        assert self._open(client, published, mine)["Location"] == f"https://network.example/{mine.id}"
        assert self._open(client, published, foreign)["Location"].rstrip("/") == page_url.rstrip("/")

    def test_a_network_that_refuses_sends_the_visitor_back(self, client, published, user, monkeypatch):
        from django.core.cache import cache

        from providers.exceptions import ProviderError

        cache.clear()

        def refuse(row):
            raise ProviderError("token expired")

        monkeypatch.setattr("apps.composer.services.fetch_post_permalink", refuse)
        services.add_block(published, "posts")
        row = self._published_post(published.workspace, user)
        response = self._open(client, published, row)
        assert response.status_code == 302
        assert "network" not in response["Location"]


@pytest.mark.django_db
class TestBlocksOnThePage:
    def _body(self, client, page):
        return client.get(reverse("bio_public:page", kwargs={"slug": page.slug}), **BROWSER).content.decode()

    def test_a_countdown_leaves_the_page_when_it_ends(self, client, published):
        from datetime import timedelta

        from django.utils import timezone

        ahead = (timezone.now() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
        behind = (timezone.now() - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
        services.add_block(published, "countdown", {"title": "Abre em breve", "ends_at": ahead})
        services.add_block(published, "countdown", {"title": "Já passou", "ends_at": behind})
        body = self._body(client, published)
        assert "Abre em breve" in body
        assert "Já passou" not in body

    def test_a_product_shows_its_description_between_name_and_price(self, client, published):
        services.add_block(
            published, "product", {"name": "Camisa", "description": "Algodão, tamanhos P ao GG", "price": "R$ 89,90"}
        )
        body = self._body(client, published)
        assert body.index("Camisa") < body.index("Algodão, tamanhos P ao GG") < body.index("R$ 89,90")

    def test_a_product_without_description_shows_no_empty_paragraph(self, client, published):
        block = services.add_block(published, "product", {"name": "Camisa"})
        BioBlock.objects.filter(pk=block.pk).update(settings={"name": "Camisa"})
        assert 'class="bio-product-description"' not in self._body(client, published)

    def test_a_product_puts_its_picture_where_it_was_asked(self, owner, workspace, client, published):
        block = services.add_block(published, "product", {"name": "Camisa", "photo": "right"})
        assert 'bio-product bio-card"' in self._body(client, published)
        _pick(owner, workspace, block, _asset(workspace))
        assert "bio-product bio-card is-right" in self._body(client, published)

    def test_a_product_refuses_a_picture_position_it_does_not_know(self, published):
        block = services.add_block(published, "product", {"name": "Camisa", "photo": 'x" onload="alert(1)'})
        assert block.settings["photo"] == "top"

    def test_text_of_the_new_blocks_is_escaped(self, client, published):
        attack = '<img src=x onerror="alert(1)">'
        services.add_block(published, "text", {"text": attack})
        services.add_block(published, "faq", {"items": [{"question": attack, "answer": attack}]})
        services.add_block(
            published, "product", {"name": attack, "description": attack, "price": attack, "url": "loja.com"}
        )
        services.add_block(published, "map", {"address": attack, "label": attack})
        assert "<img src=x" not in self._body(client, published)

    def test_a_whatsapp_number_becomes_a_wa_me_link(self):
        assert blocks.whatsapp_url("+55 (11) 98888-7777", "Olá!") == "https://wa.me/5511988887777?text=Ol%C3%A1%21"
        assert blocks.whatsapp_url("abc") == ""

    def test_a_click_on_a_new_block_is_counted_under_its_kind(self, client, published):
        block = services.add_block(published, "whatsapp", {"phone": "+5511988887777"})
        url = reverse("bio_public:click", kwargs={"slug": published.slug})
        assert client.post(url, data={"block": str(block.id)}, **BROWSER).status_code == 204
        assert BioEvent.objects.get(type=BioEvent.Type.CLICK).target == "whatsapp"
