"""The link-in-bio page: who may edit it, what the public address shows and what is counted."""

import json
from datetime import timedelta
from urllib.parse import quote

import pytest
from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from apps.bio import blocks, services, themes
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


def _allowed(response, directive: str) -> list[str]:
    """What the page's policy lets through for ``directive`` (reported instead of enforced under test)."""
    headers = response.headers
    policy = headers.get("Content-Security-Policy") or headers["Content-Security-Policy-Report-Only"]
    return policy.split(directive)[1].split(";")[0].split()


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

    @override_settings(BIO_RESERVED_SLUGS=frozenset({"reservado"}))
    def test_the_reserved_addresses_are_the_ones_of_the_setting(self, owner, workspace, organization):
        assert _post(owner, "save", workspace, {"slug": "reservado"}).status_code == 400
        assert _post(owner, "save", workspace, {"slug": "admin"}).status_code == 200
        namesake = Workspace.objects.create(name="Reservado", organization=organization)
        assert services.page_for(namesake).slug == "marca"

    def test_a_page_keeps_an_address_reserved_after_it_took_it(self, owner, workspace):
        with override_settings(BIO_RESERVED_SLUGS=frozenset()):
            assert _post(owner, "save", workspace, {"slug": "connektflow"}).status_code == 200
        assert _post(owner, "save", workspace, {"is_published": True}).status_code == 200
        page = BioPage.objects.get(workspace=workspace)
        assert (page.slug, page.is_published) == ("connektflow", True)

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
class TestPageBackground:
    def _body(self, client, page):
        return client.get(reverse("bio_public:page", kwargs={"slug": page.slug}), **BROWSER).content.decode()

    def test_a_gradient_is_drawn_from_its_two_colors(self, client, owner, workspace, published):
        theme = {
            "background": "linear",
            "page_color": "#101010",
            "page_color_2": "#f0f0f0",
            "gradient_angle": 90,
        }
        assert _post(owner, "save", workspace, {"theme": theme}).status_code == 200
        assert "linear-gradient(90deg, #101010, #F0F0F0)" in self._body(client, published)
        _post(owner, "save", workspace, {"theme": {"background": "radial", "background_position": "top"}})
        assert "radial-gradient(circle at 50% 0%, #101010, #F0F0F0)" in self._body(client, published)

    def test_spacing_fonts_and_effects_reach_the_page_only_within_their_limits(
        self, client, owner, workspace, published
    ):
        theme = {"gap": 24, "side": 400, "top": "9", "title_font": "serif", "glass": True, "motion": "yes"}
        assert _post(owner, "save", workspace, {"theme": theme}).status_code == 200
        assert BioPage.objects.get(workspace=workspace).theme == {"gap": 24, "title_font": "serif", "glass": True}
        body = self._body(client, published)
        assert "--bio-gap: 24px" in body and "--bio-side: 16px" in body
        assert 'class=" has-glass"' in body

    def test_the_image_takes_the_size_place_and_blur_the_brand_set(self, client, owner, workspace, published):
        theme = {
            "background": "image",
            "page_image": str(_asset(workspace).id),
            "image_fit": "custom",
            "image_size": 150,
            "background_position": "bottom_right",
            "image_blur": True,
            "image_blur_amount": 50,
        }
        assert _post(owner, "save", workspace, {"theme": theme}).status_code == 200
        body = self._body(client, published)
        assert '") 100% 100% / 150% auto no-repeat, ' in body and "--bio-image-blur: 20px" in body
        _post(owner, "save", workspace, {"theme": {"image_size": 9000, "image_blur_amount": "50"}})
        assert "9000%" not in self._body(client, published)
        assert BioPage.objects.get(workspace=workspace).theme.get("image_blur_amount") != "50"

    def test_a_veil_of_the_page_color_covers_the_image(self, client, owner, workspace, published):
        theme = {"background": "image", "page_image": str(_asset(workspace).id), "page_color": "#101010"}
        _post(owner, "save", workspace, {"theme": theme})
        assert "color-mix(in srgb, #101010" not in self._body(client, published)
        _post(owner, "save", workspace, {"theme": {"image_veil": 60}})
        assert "linear-gradient(color-mix(in srgb, #101010 60%, transparent)," in self._body(client, published)

    def test_a_button_calls_for_the_tap_only_in_a_known_way(self, client, owner, workspace, published):
        block = services.add_block(published, "link", {"label": "Comprar", "url": "https://loja.example"})
        _post(owner, "block_update", workspace, {"settings": {"highlight": "pulse"}}, block_id=block.id)
        assert 'class="bio-button is-pulse"' in self._body(client, published)
        _post(owner, "block_update", workspace, {"settings": {"highlight": 'x" onclick="1'}}, block_id=block.id)
        assert 'class="bio-button is-pulse"' in self._body(client, published)
        _post(owner, "save", workspace, {"theme": {"press": True, "motion": True, "motion_style": "zoom"}})
        _post(owner, "save", workspace, {"header": {"ring": True}})
        body = self._body(client, published)
        assert 'class=" has-motion has-press has-motion-zoom"' in body and "text-center has-ring" in body
        _post(owner, "save", workspace, {"theme": {"motion_style": "spin"}})
        assert "has-motion-rise" in self._body(client, published)

    def test_the_page_loads_only_the_font_files_of_the_families_in_use(self, client, owner, workspace, published):
        assert "@font-face" not in self._body(client, published)
        _post(owner, "save", workspace, {"theme": {"title_font": "pacifico", "font": "poppins"}})
        body = self._body(client, published)
        assert body.count("@font-face") == 3
        assert "fonts/bio/pacifico-latin-400.woff2" in body and "fonts/bio/poppins-latin-700.woff2" in body
        assert "--bio-title-font: 'Pacifico'," in body

    def test_every_font_file_offered_exists(self):
        for font in themes.FONTS.values():
            for path, _weight in font.get("files", ()):
                assert (settings.BASE_DIR / "static" / "fonts" / path).is_file(), path

    def test_the_image_is_blurred_only_while_there_is_one(self, client, owner, workspace, published):
        _post(owner, "save", workspace, {"theme": {"background": "image", "image_blur": True}})
        assert 'has-image_blur"' not in self._body(client, published)
        _post(owner, "save", workspace, {"theme": {"page_image": str(_asset(workspace).id)}})
        assert 'has-image_blur"' in self._body(client, published)

    def test_unknown_background_options_are_dropped(self, owner, workspace):
        theme = {"background": "url(x)", "gradient_angle": 91, "image_fit": "x", "page_color_2": "red"}
        assert _post(owner, "save", workspace, {"theme": theme}).status_code == 200
        assert BioPage.objects.get(workspace=workspace).theme == {}
        assert _post(owner, "save", workspace, {"theme": {"page_image": 'x") , url("y'}}).status_code == 400
        assert BioPage.objects.get(workspace=workspace).theme == {}

    def test_a_gallery_image_is_drawn_over_the_color_and_can_be_removed(self, client, owner, workspace, published):
        asset = _asset(workspace)
        theme = {"background": "image", "page_image": str(asset.id), "page_color": "#123456", "image_fit": "contain"}
        response = _post(owner, "save", workspace, {"theme": theme})
        assert response.json()["page"]["background_url"] == asset.file.url
        assert f'url("{asset.file.url}") 50% 50% / contain no-repeat, #123456' in self._body(client, published)

        response = _post(owner, "save", workspace, {"theme": {"page_image": ""}})
        assert response.json()["page"]["background_url"] == ""
        assert "page_image" not in BioPage.objects.get(workspace=workspace).theme
        assert "url(" not in self._body(client, published).split("--bio-background:")[1].split(";")[0]

    def test_another_brands_file_is_refused_and_one_deleted_leaves_the_page(
        self, client, owner, workspace, other_workspace, published
    ):
        foreign = _asset(other_workspace)
        refused = _post(owner, "save", workspace, {"theme": {"background": "image", "page_image": str(foreign.id)}})
        assert refused.status_code == 400
        assert BioPage.objects.get(workspace=workspace).theme == {}

        mine = _asset(workspace)
        _post(owner, "save", workspace, {"theme": {"background": "image", "page_image": str(mine.id)}})
        address = mine.file.url
        mine.delete()
        assert address not in self._body(client, published)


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

    def test_only_the_video_player_is_told_where_it_is_shown(self, client, published):
        """YouTube plays only for a page that names itself; the other players get no referrer."""
        services.add_block(published, "video", {"url": "https://youtu.be/dQw4w9WgXcQ"})
        services.add_block(published, "music", {"url": "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"})
        body = client.get(reverse("bio_public:page", kwargs={"slug": published.slug}), **BROWSER).content.decode()
        video = body.split('data-bio-embed="https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ')[1].split(">")[0]
        music = body.split('data-bio-embed="https://open.spotify.com/embed/track/4cOdK2wGLETKBW3PvgPWqT')[1].split(">")[
            0
        ]
        assert 'data-bio-embed-referrer="strict-origin-when-cross-origin"' in video
        assert "data-bio-embed-referrer" not in music
        assert "frame.referrerPolicy = cover.dataset.bioEmbedReferrer" in body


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
        assert 'class="bio-header is-circle is-medium is-center text-center"' in body
        assert 'class="bio-title"' in body and "Pães todo dia" in body

    def test_only_known_options_are_kept(self, owner, workspace):
        attack = {"photo": 'cover" onload="alert(1)', "size": "huge", "align": "left", "visible": "no", "other": 1}
        state = _post(owner, "save", workspace, {"header": attack}).json()["page"]["header"]
        assert state == {
            "photo": "circle",
            "size": "medium",
            "align": "left",
            "text_place": "below",
            "visible": True,
            "show_title": True,
            "show_headline": True,
            "share": True,
            "subscribe": False,
            "ring": False,
            "text_align": "left",
            "subscribe_to": "contacts",
            "subscribe_form": {"url": "", "name_field": "name", "email_field": "email", "extra": []},
        }
        state = _post(owner, "save", workspace, {"header": {"photo": "cover"}}).json()["page"]["header"]
        assert (state["photo"], state["align"]) == ("cover", "left")

    def test_the_picture_and_the_text_are_placed_apart(self, client, owner, workspace, published):
        header = {"align": "right", "text_align": "left", "text_place": "beside"}
        _post(owner, "save", workspace, {"header": header})
        assert "is-right text-left has-side-text" in self._body(client, published)
        _post(owner, "save", workspace, {"header": {"photo": "cover"}})
        assert "has-side-text" not in self._body(client, published).split("</style>")[1]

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

    def test_the_editor_does_not_offer_the_picture_behind_the_page(self, owner, workspace):
        config = owner.get(reverse("bio:editor", kwargs={"workspace_id": workspace.id})).context["bio_config"]
        offered = [option["key"] for option in config["header_choices"]["photo"]]
        assert "background" not in offered and "cover" in offered
        assert [option["key"] for option in config["background_choices"]["background"]] == [
            "color",
            "linear",
            "radial",
            "image",
        ]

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

    MAUTIC = {
        "url": "mautic.padaria.com/form/submit?formId=3",
        "name_field": "mauticform[nome]",
        "email_field": "mauticform[email]",
        "extra": [{"name": "mauticform[formId]", "value": "3"}, {"name": "mauticform[return]", "value": ""}],
    }

    def _may_post_to(self, response) -> list[str]:
        """Where the page's forms may post."""
        return _allowed(response, "form-action")

    def _to_form(self, owner, workspace, form):
        header = {"subscribe": True, "subscribe_to": "form", "subscribe_form": form}
        return _post(owner, "save", workspace, {"header": header}).json()["page"]["header"]

    def test_the_window_posts_to_the_form_of_another_tool_and_nothing_here(self, client, owner, workspace, published):
        from apps.contacts.models import Contact

        kept = self._to_form(owner, workspace, self.MAUTIC)["subscribe_form"]
        assert kept == {**self.MAUTIC, "url": "https://mautic.padaria.com/form/submit?formId=3"}

        response = client.get(f"/bio/{published.slug}")
        window = response.content.decode().split('id="bio-subscribe"')[1].split("</dialog>")[0]
        assert 'action="https://mautic.padaria.com/form/submit?formId=3" method="post" target="_blank"' in window
        assert 'type="text" name="mauticform[nome]"' in window and 'type="email" name="mauticform[email]"' in window
        assert '<input type="hidden" name="mauticform[formId]" value="3">' in window
        assert '<input type="hidden" name="mauticform[return]" value="">' in window
        # Neither the app's own way in nor its trap field goes to the other tool.
        assert "data-bio-form" not in window and 'name="website"' not in window
        assert "https:" in self._may_post_to(response)

        assert self._subscribe(client, published, name="Ana", email="ana@example.com").status_code == 404
        assert not Contact.objects.filter(workspace=workspace).exists()

    def test_only_a_page_with_another_tools_form_may_post_outside(self, client, owner, workspace, published):
        _post(owner, "save", workspace, {"header": {"subscribe": True}})
        response = client.get(f"/bio/{published.slug}")
        assert "https:" not in self._may_post_to(response)
        # Turned off, the window is not drawn and the page posts nowhere else.
        self._to_form(owner, workspace, self.MAUTIC)
        _post(owner, "save", workspace, {"header": {"subscribe": False}})
        response = client.get(f"/bio/{published.slug}")
        assert 'id="bio-subscribe"' not in response.content.decode()
        assert "https:" not in self._may_post_to(response)

    @pytest.mark.parametrize(
        "address",
        ["", "http://mautic.padaria.com/form/submit", "https://ana:senha@mautic.padaria.com/f", "javascript:alert(1)"],
    )
    def test_without_an_address_that_passes_who_subscribes_stays_a_contact(
        self, client, owner, workspace, published, address
    ):
        from apps.contacts.models import Contact

        assert self._to_form(owner, workspace, {**self.MAUTIC, "url": address})["subscribe_form"]["url"] == ""
        window = client.get(f"/bio/{published.slug}").content.decode().split('id="bio-subscribe"')[1]
        assert 'data-bio-action="/subscribe"' in window and "mautic" not in window.split("</dialog>")[0]
        assert self._subscribe(client, published, name="Ana", email="ana@example.com").status_code == 200
        assert Contact.objects.filter(workspace=workspace).count() == 1

    def test_field_names_and_parameters_that_could_leave_the_form_are_not_kept(
        self, client, owner, workspace, published
    ):
        form = {
            "url": "https://lista.exemplo.com/subscribe/post?u=1&id=2",
            "name_field": 'FNAME" onfocus="x',
            "email_field": "EMAIL",
            "extra": [
                {"name": "b_1_2", "value": '"><script>alert(1)</script>'},
                {"name": "com espaço", "value": "x"},
                {"name": "", "value": "sem nome"},
                "texto solto",
                *({"name": f"extra{index}", "value": "1"} for index in range(20)),
            ],
        }
        kept = self._to_form(owner, workspace, form)["subscribe_form"]
        assert (kept["name_field"], kept["email_field"]) == ("name", "EMAIL")
        assert len(kept["extra"]) == themes.MAX_SUBSCRIBE_EXTRAS and kept["extra"][1]["name"] == "extra0"
        window = (
            client.get(f"/bio/{published.slug}").content.decode().split('id="bio-subscribe"')[1].split("</dialog>")[0]
        )
        assert 'action="https://lista.exemplo.com/subscribe/post?u=1&amp;id=2"' in window
        assert "<script>" not in window and "onfocus" not in window
        assert 'name="b_1_2" value="&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;"' in window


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

    def test_replacing_removes_the_blocks_the_page_had_and_keeps_their_clicks(self, owner, workspace, other_workspace):
        page = services.page_for(workspace)
        old = services.add_block(page, "link", {"label": "Site", "url": "padaria.com"})
        BioEvent.objects.create(page=page, block=old, type=BioEvent.Type.CLICK)
        foreign = services.add_block(services.page_for(other_workspace), "link", {"label": "Outro", "url": "outro.com"})
        response = _post(owner, "layout_apply", workspace, {"key": "store", "replace": True})
        assert response.status_code == 200
        rows = list(page.blocks.all())
        assert old.id not in [row.id for row in rows]
        assert [row.type for row in rows] == [kind for kind, _settings in LAYOUTS["store"]["blocks"]]
        assert [state["id"] for state in response.json()["blocks"]] == [str(row.id) for row in rows]
        assert BioEvent.objects.filter(page=page, type=BioEvent.Type.CLICK, block__isnull=True).count() == 1
        assert BioBlock.objects.filter(id=foreign.id).exists()

    def test_a_full_page_takes_a_structure_only_in_place_of_its_blocks(self, owner, workspace, monkeypatch):
        page = services.page_for(workspace)
        services.add_block(page, "link", {"label": "Site", "url": "padaria.com"})
        monkeypatch.setattr(services, "MAX_BLOCKS", len(LAYOUTS["store"]["blocks"]))
        assert _post(owner, "layout_apply", workspace, {"key": "store"}).status_code == 400
        assert _post(owner, "layout_apply", workspace, {"key": "store", "replace": True}).status_code == 200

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


class TestPagePresentationOutside:
    """What the browser's tab, a search engine and a shared link show."""

    def _head(self, client, page):
        with override_settings(BIO_PAGE_URL="http://testserver/bio"):
            return client.get(f"/bio/{page.slug}").content.decode().split("<style>")[0]

    def test_without_settings_the_page_presents_itself_with_its_own_name(self, client, published):
        head = self._head(client, published)
        assert f"<title>{services.display_title(published)}</title>" in head
        assert "favicon/favicon.ico" in head

    def test_the_title_description_and_pictures_set_reach_the_head(self, client, owner, workspace, published):
        icon, picture = _asset(workspace), _asset(workspace)
        seo = {"title": "  Pães & doces  ", "description": "x" * 400, "favicon": str(icon.id), "image": str(picture.id)}
        assert _post(owner, "save", workspace, {"seo": seo}).status_code == 200
        stored = BioPage.objects.get(workspace=workspace).seo
        assert stored["title"] == "Pães & doces" and len(stored["description"]) == 160
        head = self._head(client, published)
        assert "<title>Pães &amp; doces</title>" in head
        assert '<meta property="og:title" content="Pães &amp; doces">' in head
        assert "favicon/favicon.ico" not in head
        assert 'property="og:image"' in head

    def test_a_picture_can_be_taken_away(self, owner, workspace):
        _post(owner, "save", workspace, {"seo": {"favicon": str(_asset(workspace).id), "title": "Loja"}})
        _post(owner, "save", workspace, {"seo": {"favicon": ""}})
        assert BioPage.objects.get(workspace=workspace).seo == {"title": "Loja"}

    def test_another_brands_file_is_refused(self, owner, workspace, other_workspace):
        foreign = _asset(other_workspace)
        assert _post(owner, "save", workspace, {"seo": {"image": str(foreign.id)}}).status_code == 400
        assert BioPage.objects.get(workspace=workspace).seo == {}

    def test_what_is_not_a_setting_is_left_out(self, owner, workspace):
        _post(owner, "save", workspace, {"seo": {"title": 5, "favicon": "x", "robots": "noindex"}})
        assert BioPage.objects.get(workspace=workspace).seo == {}


class TestMapBlock:
    MAP = "https://www.google.com/maps?q=Rua%20A%2C%2010%20%26%20B&amp;output=embed"

    def test_the_map_is_offered_only_when_the_brand_asks_for_it(self, client, owner, workspace, published):
        block = services.add_block(published, "map", {"address": "Rua A, 10 & B"})
        with override_settings(BIO_PAGE_URL="http://testserver/bio"):
            response = client.get(f"/bio/{published.slug}")
            assert "google.com/maps?q=" not in response.content.decode()
            _post(owner, "block_update", workspace, {"settings": {"show": "map"}}, block_id=block.id)
            response = client.get(f"/bio/{published.slug}")
        assert f'data-bio-embed="{self.MAP}"' in response.content.decode()
        policy = (
            response.headers.get("Content-Security-Policy") or response.headers["Content-Security-Policy-Report-Only"]
        )
        assert "https://www.google.com" in policy

    def test_a_visitor_is_sent_no_frame_of_the_map_only_its_cover(self, client, owner, workspace, published):
        services.add_block(published, "map", {"address": "Rua A, 10 & B", "show": "map"})
        with override_settings(BIO_PAGE_URL="http://testserver/bio"):
            body = client.get(f"/bio/{published.slug}").content.decode()
        assert "<iframe" not in body
        assert "data-bio-embed-auto" in body
        preview = owner.get(reverse("bio:preview", kwargs={"workspace_id": workspace.id})).content.decode()
        assert f'<iframe class="bio-frame is-map" src="{self.MAP}"' in preview


@pytest.mark.django_db
class TestCookieNotice:
    NOTICE = '<div class="bio-consent"'
    PREFERENCES = '<button type="button" data-bio-consent-open>'

    def _body(self, client, page):
        with override_settings(BIO_PAGE_URL="http://testserver/bio"):
            return client.get(f"/bio/{page.slug}").content.decode()

    def _notice(self, body) -> str:
        """The sentence the notice says."""
        return body.split(self.NOTICE, 1)[1].split("<p>", 1)[1].split("</p>", 1)[0]

    def test_a_page_with_nothing_from_another_service_asks_nothing(self, client, published):
        services.add_block(published, "link", {"label": "Loja", "url": "loja.com"})
        services.add_block(published, "map", {"address": "Rua A, 10"})
        body = self._body(client, published)
        assert self.NOTICE not in body
        assert self.PREFERENCES not in body
        assert 'href="https://connektflow.com.br/privacidade/"' in body
        assert 'href="https://connektflow.com.br/termos/"' in body

    def test_the_notice_names_each_service_the_page_brings_once(self, client, published):
        services.add_block(published, "video", {"url": "https://youtu.be/dQw4w9WgXcQ"})
        services.add_block(published, "music", {"url": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"})
        services.add_block(published, "music", {"url": "https://open.spotify.com/album/1DFixLWuPkv3KT3TnV35m3"})
        services.add_block(published, "map", {"address": "Rua A, 10", "show": "map"})
        body = self._body(client, published)
        assert "(YouTube, Spotify, Google Maps)" in self._notice(body)
        assert 'data-bio-consent-services="YouTube,Spotify,Google Maps" hidden>' in body
        assert self.PREFERENCES in body

    def test_a_block_the_visitor_does_not_get_brings_no_notice(self, client, published):
        services.add_block(published, "video")
        hidden = services.add_block(
            published, "music", {"url": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"}
        )
        services.update_block(hidden, is_enabled=False)
        assert self.NOTICE not in self._body(client, published)

    def test_the_preview_of_the_editor_asks_nothing(self, owner, workspace, published):
        services.add_block(published, "video", {"url": "https://youtu.be/dQw4w9WgXcQ"})
        preview = owner.get(reverse("bio:preview", kwargs={"workspace_id": workspace.id})).content.decode()
        assert self.NOTICE not in preview
        assert self.PREFERENCES not in preview


@pytest.mark.django_db
class TestGoogleAnalytics:
    """The brand's own Google Analytics: only a measurement id is kept, and only who accepts is measured."""

    ID = "G-ABC1234567"
    TAG_HOST = "https://www.googletagmanager.com"

    def _get(self, client, page):
        with override_settings(BIO_PAGE_URL="http://testserver/bio"):
            return client.get(f"/bio/{page.slug}")

    @pytest.mark.parametrize(
        ("typed", "kept"),
        [
            ("G-ABC1234567", "G-ABC1234567"),
            ("  g-abc1234567 ", "G-ABC1234567"),
            ("UA-12345-1", None),
            ("GTM-ABC123", None),
            ("G-ABC123');alert(1)//", None),
            ('G-ABC1234567" onload="x', None),
            (12345, None),
        ],
    )
    def test_only_a_measurement_id_is_kept(self, owner, workspace, typed, kept):
        state = _post(owner, "save", workspace, {"seo": {"analytics": typed}}).json()["page"]["seo"]
        assert state["analytics"] == (kept or "")
        assert BioPage.objects.get(workspace=workspace).seo.get("analytics") == kept

    def test_what_stops_being_an_id_takes_analytics_off_the_page(self, owner, workspace):
        _post(owner, "save", workspace, {"seo": {"analytics": self.ID, "title": "Loja"}})
        _post(owner, "save", workspace, {"seo": {"analytics": "G-"}})
        assert BioPage.objects.get(workspace=workspace).seo == {"title": "Loja"}

    def test_a_page_without_an_id_lets_no_tag_in(self, client, published):
        response = self._get(client, published)
        assert "data-bio-analytics=" not in response.content.decode()
        assert self.TAG_HOST not in _allowed(response, "script-src")
        assert not [source for source in _allowed(response, "connect-src") if "google" in source]

    def test_the_page_asks_before_measuring_and_lets_the_tag_in(self, client, owner, workspace, published):
        _post(owner, "save", workspace, {"seo": {"analytics": self.ID}})
        response = self._get(client, published)
        body = response.content.decode()
        assert f'data-bio-consent-services="Google Analytics" data-bio-analytics="{self.ID}" hidden>' in body
        assert "Google Analytics" in body.split(TestCookieNotice.NOTICE, 1)[1].split("<p>", 1)[1].split("</p>", 1)[0]
        assert TestCookieNotice.PREFERENCES in body
        # The tag is fetched by the page's script after an acceptance, never sent with the page.
        assert f'src="{self.TAG_HOST}' not in body
        assert self.TAG_HOST in _allowed(response, "script-src")
        assert "https://*.google-analytics.com" in _allowed(response, "connect-src")

    def test_analytics_is_named_after_the_services_of_the_blocks(self, client, owner, workspace, published):
        services.add_block(published, "video", {"url": "https://youtu.be/dQw4w9WgXcQ"})
        _post(owner, "save", workspace, {"seo": {"analytics": self.ID}})
        body = self._get(client, published).content.decode()
        assert 'data-bio-consent-services="YouTube,Google Analytics"' in body

    def test_the_preview_of_the_editor_measures_nothing(self, owner, workspace, published):
        _post(owner, "save", workspace, {"seo": {"analytics": self.ID}})
        preview = owner.get(reverse("bio:preview", kwargs={"workspace_id": workspace.id})).content.decode()
        assert "data-bio-analytics=" not in preview
        assert TestCookieNotice.NOTICE not in preview


@pytest.mark.django_db
class TestHighlightCard:
    def test_only_colors_and_numbers_within_the_limits_reach_the_page(self, client, owner, workspace, published):
        block = services.add_block(published, "feature", {"title": "Consultoria"})
        patch = {
            "fill": "gradient",
            "color": "#00aa55",
            "color_end": "red; background: url(x)",
            "text_color": "#111111",
            "photo_x": 400,
            "badge_size": "80",
            "corners": "straight",
        }
        assert _post(owner, "block_update", workspace, {"settings": patch}, block_id=block.id).status_code == 200
        block.refresh_from_db()
        assert block.settings["color"] == "#00AA55"
        assert block.settings["color_end"] == "#0B1B34"
        assert block.settings["photo_x"] == 0
        assert block.settings["badge_size"] == 80
        with override_settings(BIO_PAGE_URL="http://testserver/bio"):
            body = client.get(f"/bio/{published.slug}").content.decode()
        assert "--feature-fill: linear-gradient(135deg, #00AA55, #0B1B34)" in body
        assert 'class="bio-feature is-straight"' in body
        assert "url(x)" not in body

    def test_each_picture_goes_to_its_own_place(self, owner, workspace, published):
        block = services.add_block(published, "feature", {"title": "Consultoria"})
        photo, seal = _asset(workspace, name="pessoa.png"), _asset(workspace, name="selo.png")
        assert _pick(owner, workspace, block, photo).status_code == 200
        assert _pick(owner, workspace, block, seal, item="badge").status_code == 200
        block.refresh_from_db()
        assert (block.settings["image"], block.settings["badge"]) == (str(photo.id), str(seal.id))
        entry = next(item for item in services.render_context(published)["blocks"] if item["id"] == str(block.id))
        assert entry["image"] and entry["badge"] and entry["photo_side"] == "left"

        assert _pick(owner, workspace, block, seal, item="color").status_code == 400
        url = reverse("bio:block_image", kwargs={"workspace_id": workspace.id, "block_id": block.id})
        assert owner.post(url, data={"remove": "1", "item": "badge"}).status_code == 200
        block.refresh_from_db()
        assert (block.settings["image"], block.settings["badge"]) == (str(photo.id), "")
