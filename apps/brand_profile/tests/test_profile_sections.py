"""The profile beyond its essentials: the lists, the gallery images, agents' suggestions and the review reminder."""

import io
import json
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.brand_profile import services, suggestions
from apps.brand_profile.forms import CARD_FORMS, ITEM_FORMS, MASCOT_FORMS
from apps.brand_profile.models import (
    BrandMascot,
    BrandOffer,
    BrandPersona,
    BrandProfileAsset,
    BrandProfileSuggestion,
    BrandProof,
    BrandReferenceText,
)
from apps.calendar.models import DateSegment, WorkspaceDateSegment
from apps.composer.models import ContentCategory
from apps.media_library.models import MediaAsset
from apps.members.models import WorkspaceMembership
from apps.notifications.models import EventType, Notification
from apps.workspaces.models import Workspace

Role = WorkspaceMembership.WorkspaceRole
Status = BrandProfileSuggestion.Status


@pytest.fixture
def workspace(db, organization):
    return Workspace.objects.create(name="Padaria Ana", organization=organization)


@pytest.fixture
def other_workspace(db, organization):
    return Workspace.objects.create(name="Outra Marca", organization=organization)


@pytest.fixture
def profile(workspace):
    return services.profile_for(workspace)


@pytest.fixture
def owner(client, workspace, org_owner, user):
    WorkspaceMembership.objects.create(user=user, workspace=workspace, workspace_role=Role.OWNER)
    client.force_login(user)
    return client


def _url(name, workspace, **kwargs):
    return reverse(f"brand_profile:{name}", kwargs={"workspace_id": workspace.id, **kwargs})


def _tone(response):
    return json.loads(response.headers["HX-Trigger"])["showToast"]["tone"]


def _image(workspace, name="foto.png", media_type=MediaAsset.MediaType.IMAGE, size=(4, 4)):
    picture = io.BytesIO()
    Image.new("RGB", size, "red").save(picture, format="PNG")
    return MediaAsset.objects.create(
        organization=workspace.organization,
        workspace=workspace,
        file=SimpleUploadedFile(name, picture.getvalue()),
        filename=name,
        media_type=media_type,
    )


@pytest.mark.django_db
class TestTabs:
    @pytest.mark.parametrize("tab", [*services.TABS, "nonsense"])
    def test_every_tab_opens_and_an_unknown_one_falls_back(self, owner, workspace, profile, tab):
        BrandOffer.objects.create(profile=profile, name="Pão de fermentação natural", objections=["É caro"])
        BrandPersona.objects.create(profile=profile, name="Marina", pains=["Falta de tempo"])
        BrandProof.objects.create(profile=profile, text="500 clientes por semana")
        response = owner.get(_url("index", workspace), {"tab": tab})
        assert response.status_code == 200
        assert response.context["tab"] == (tab if tab in services.TABS else "essentials")

    def test_the_body_fetched_again_keeps_the_tab(self, owner, workspace):
        response = owner.get(_url("index", workspace), {"tab": "visual", "partial": "body"}, HTTP_HX_REQUEST="true")
        assert response.status_code == 200
        assert "partial=body&tab=visual" in response.content.decode()

    def test_the_content_cards_save(self, owner, workspace, profile):
        saves = {
            "strategy": {"strategy": "Educar antes de vender."},
            "formats": {"formats": ["reels", "carousel"]},
            "rhythm": {"weekdays": ["0", "3"], "monthly_post_goal": "12"},
            "themes": {"themes": "Bastidores da fornada\nReceita da semana"},
            "rules": {"dos": "Citar a origem dos ingredientes", "donts": "Prometer emagrecimento", "extra_ctas": ""},
            "palette": {
                "primary_color": "#7c3aed",
                "secondary_color": "#111111",
                "name_1": "Trigo",
                "color_1": "#F5DEB3",
            },
            "typography": {
                "heading_font": "Fraunces",
                "body_font": "Inter",
                "font_1": "",
                "use_1": "Sem fonte",
                "font_3": "Caveat",
                "use_3": "Citações",
            },
            "image_style": {"image_style": "luz natural, close", "image_style_notes": "Sem banco de imagens."},
            "guidelines": {"guidelines": "Nunca distorcer a logo."},
        }
        for card, data in saves.items():
            response = owner.post(_url("card_edit", workspace, card=card), data, HTTP_HX_REQUEST="true")
            assert response.status_code == 204, (card, response.content.decode()[:400])
        profile.refresh_from_db()
        workspace.refresh_from_db()
        assert profile.formats == ["reels", "carousel"]
        assert profile.weekdays == [0, 3]
        assert workspace.monthly_post_goal == 12
        assert profile.themes == ["Bastidores da fornada", "Receita da semana"]
        assert profile.donts == ["Prometer emagrecimento"]
        assert workspace.primary_color == "#7C3AED"
        assert profile.palette == [{"name": "Trigo", "color": "#F5DEB3"}]
        assert profile.extra_fonts == [{"font": "Caveat", "use": "Citações"}]
        assert services.profile_for_agents(profile)["visual"]["extra_fonts"] == profile.extra_fonts
        assert profile.image_style == ["luz natural", "close"]

    def test_a_colour_that_is_not_a_code_is_refused(self, owner, workspace, profile):
        data = {"primary_color": "#7C3AED", "secondary_color": "#111111", "color_1": "red; background: url(x)"}
        response = owner.post(_url("card_edit", workspace, card="palette"), data, HTTP_HX_REQUEST="true")
        assert response.status_code == 200
        profile.refresh_from_db()
        assert profile.palette == []


@pytest.mark.django_db
class TestLists:
    def test_an_offer_is_added_changed_and_removed(self, owner, workspace, profile):
        data = {
            "name": "Cesta de café",
            "kind": "product",
            "price_policy": "range",
            "price_text": "R$ 80 a 120",
            "objections": "É caro\nNão entrega",
        }
        assert owner.post(_url("item_add", workspace, kind="offering"), data).status_code == 204
        offer = profile.offers.get()
        assert offer.objections == [{"objection": "É caro", "answer": ""}, {"objection": "Não entrega", "answer": ""}]
        assert services.profile_for_agents(profile)["offers"][0]["kind"] == "product"
        # The window opens with the examples of the kind the offer has.
        window = owner.get(_url("item_edit", workspace, kind="offering", item_id=offer.id)).content.decode()
        assert 'placeholder="ex.: R$ 89,90"' in window
        # An offer is a product or a service: it is not saved without saying which.
        assert owner.post(_url("item_add", workspace, kind="offering"), {**data, "kind": ""}).status_code == 200
        assert owner.post(_url("item_add", workspace, kind="offering"), {**data, "kind": "both"}).status_code == 200
        assert profile.offers.count() == 1

        edit = owner.post(_url("item_edit", workspace, kind="offering", item_id=offer.id), {**data, "name": "Cesta"})
        assert edit.status_code == 204
        offer.refresh_from_db()
        assert offer.name == "Cesta"

    def test_an_objection_is_kept_with_its_answer_and_agents_read_both(self, owner, workspace, profile):
        # A sentence kept the old way is read as an objection and, after its question mark, the answer.
        offer = BrandOffer.objects.create(
            profile=profile, name="Site", objections=["O site é meu se eu cancelar? Sim, é do cliente.", "É caro"]
        )
        assert offer.objection_pairs == [
            {"objection": "O site é meu se eu cancelar?", "answer": "Sim, é do cliente."},
            {"objection": "É caro", "answer": ""},
        ]
        url = _url("item_edit", workspace, kind="offering", item_id=offer.id)
        window = owner.get(url).content.decode()
        assert 'value="O site é meu se eu cancelar?"' in window and 'value="Sim, é do cliente."' in window

        data = {
            "name": "Site",
            "kind": "service",
            "price_policy": "none",
            "objection_2": "É caro",
            "answer_2": "Parcelamos em 12 vezes.",
        }
        assert owner.post(url, data).status_code == 204
        offer.refresh_from_db()
        assert offer.objections == [{"objection": "É caro", "answer": "Parcelamos em 12 vezes."}]
        assert services.profile_for_agents(profile)["offers"][0]["objections"] == offer.objections
        # An answer on its own says nothing to an agent.
        assert (
            owner.post(url, {"name": "Site", "kind": "service", "price_policy": "none", "answer_1": "Sim."}).status_code
            == 200
        )

        assert owner.post(_url("item_delete", workspace, kind="offering", item_id=offer.id)).status_code == 204
        assert not profile.offers.exists()

    def test_offers_move_and_stop_at_the_edges(self, owner, workspace, profile):
        first, second, third = (
            BrandOffer.objects.create(profile=profile, name=name, position=position)
            for position, name in enumerate(["A", "B", "C"])
        )
        assert owner.post(_url("offer_move", workspace, item_id=third.id, direction="up")).status_code == 204
        assert [offer.name for offer in profile.offers.all()] == ["A", "C", "B"]
        owner.post(_url("offer_move", workspace, item_id=first.id, direction="up"))
        assert [offer.name for offer in profile.offers.all()] == ["A", "C", "B"]
        assert owner.post(_url("offer_move", workspace, item_id=first.id, direction="sideways")).status_code == 404

    def test_a_duplicate_goes_to_the_end_and_respects_the_limit(self, owner, workspace, profile):
        offer = BrandOffer.objects.create(profile=profile, name="Cesta", objections=["É caro"])
        assert owner.post(_url("offer_duplicate", workspace, item_id=offer.id)).status_code == 204
        copy = profile.offers.last()
        assert copy.pk != offer.pk and copy.objection_pairs == offer.objection_pairs and copy.position == 1

        limit = ITEM_FORMS["offering"].limit
        for number in range(limit - 2):
            BrandOffer.objects.create(profile=profile, name=f"Oferta {number}", position=number + 2)
        response = owner.post(_url("offer_duplicate", workspace, item_id=offer.id))
        assert _tone(response) == "error"
        assert profile.offers.count() == limit

    @pytest.mark.parametrize("kind", ["offering", "proof", "persona"])
    def test_another_brands_item_is_out_of_reach(self, owner, workspace, other_workspace, kind):
        theirs = services.profile_for(other_workspace)
        item = {
            "offering": lambda: BrandOffer.objects.create(profile=theirs, name="Deles"),
            "proof": lambda: BrandProof.objects.create(profile=theirs, text="Deles"),
            "persona": lambda: BrandPersona.objects.create(profile=theirs, name="Deles"),
        }[kind]()
        assert owner.get(_url("item_edit", workspace, kind=kind, item_id=item.id)).status_code == 404
        assert owner.post(_url("item_delete", workspace, kind=kind, item_id=item.id)).status_code == 404
        if kind == "offering":
            assert owner.post(_url("offer_move", workspace, item_id=item.id, direction="up")).status_code == 404
            assert owner.post(_url("offer_duplicate", workspace, item_id=item.id)).status_code == 404
        if kind == "persona":
            assert owner.post(_url("persona_photo", workspace, item_id=item.id)).status_code == 404
        assert type(item).objects.filter(pk=item.pk).exists()

    def test_an_unknown_kind_of_item_does_not_exist(self, owner, workspace):
        assert owner.get(_url("item_add", workspace, kind="secret")).status_code == 404

    @pytest.mark.parametrize("role", [Role.EDITOR, Role.VIEWER])
    def test_only_owners_and_managers_change_the_lists(self, client, workspace, org_owner, user, profile, role):
        WorkspaceMembership.objects.create(user=user, workspace=workspace, workspace_role=role)
        client.force_login(user)
        offer = BrandOffer.objects.create(profile=profile, name="Cesta")
        persona = BrandPersona.objects.create(profile=profile, name="Marina")
        suggestion = suggestions.propose(profile, "offer", {"offer_summary": "Pães"})
        posts = [
            _url("item_add", workspace, kind="offering"),
            _url("item_delete", workspace, kind="offering", item_id=offer.id),
            _url("offer_move", workspace, item_id=offer.id, direction="up"),
            _url("offer_duplicate", workspace, item_id=offer.id),
            _url("persona_photo", workspace, item_id=persona.id),
            _url("asset_add", workspace, role="logo"),
            _url("mascot_edit", workspace),
            _url("suggestion_accept", workspace, suggestion_id=suggestion.id),
            _url("suggestion_review", workspace, suggestion_id=suggestion.id),
            _url("suggestion_dismiss", workspace, suggestion_id=suggestion.id),
        ]
        for url in posts:
            assert client.post(url, {"name": "X"}).status_code == 403, url
        assert profile.offers.count() == 1
        suggestion.refresh_from_db()
        assert suggestion.status == Status.PENDING
        # The team reads the tabs, without the suggestions meant for who answers them.
        page = client.get(_url("index", workspace), {"tab": "offer"})
        assert page.status_code == 200
        assert page.context["pending_suggestions"] == []


@pytest.mark.django_db
class TestImages:
    def test_gallery_images_join_the_profile_once_and_leave_it(self, owner, workspace, profile):
        first, second = _image(workspace, "a.png"), _image(workspace, "b.png")
        ids = f"{first.id},{second.id}"
        assert owner.post(_url("asset_add", workspace, role="reference"), {"asset": ids}).status_code == 204
        assert owner.post(_url("asset_add", workspace, role="reference"), {"asset": ids}).status_code == 204
        assert profile.assets.filter(role="reference").count() == 2
        assert [image["name"] for image in services.profile_images(profile)["reference"]] == ["a.png", "b.png"]

        link = profile.assets.first()
        assert owner.post(_url("asset_remove", workspace, link_id=link.id)).status_code == 204
        assert profile.assets.count() == 1
        assert MediaAsset.objects.filter(pk=link.asset_id).exists()

    def test_the_gallery_window_opens_on_the_brand_folder_made_once(self, owner, workspace, profile):
        first = owner.get(_url("index", workspace), {"tab": "visual"})
        second = owner.get(_url("index", workspace))
        folder = services.media_folder(workspace)
        assert folder.workspace_id == workspace.id and folder.parent_folder_id is None
        assert first.context["brand_folder_id"] == second.context["brand_folder_id"] == str(folder.id)
        assert f"folder={folder.id}" in first.content.decode()

    def test_a_named_version_of_the_logo_keeps_one_image_and_a_new_pick_replaces_it(self, owner, workspace, profile):
        first, second = _image(workspace, "claro.png"), _image(workspace, "novo.png")
        for role in services.LOGO_SLOTS:
            assert owner.post(_url("asset_add", workspace, role=role), {"asset": str(first.id)}).status_code == 204
        assert owner.post(_url("asset_add", workspace, role="logo_dark"), {"asset": str(second.id)}).status_code == 204

        images = services.profile_images(profile)
        assert [image["name"] for image in images["logo_dark"]] == ["novo.png"]
        assert [image["name"] for image in images["logo_light"]] == ["claro.png"]
        assert [image["name"] for image in images["icon"]] == ["claro.png"]
        assert [image["name"] for image in images["icon_dark"]] == ["claro.png"]
        page = owner.get(_url("index", workspace), {"tab": "visual"})
        slots = page.context["logo_slots"]
        assert [slot["image"]["name"] for slot in slots] == ["claro.png", "novo.png", "claro.png", "claro.png"]
        assert [slot["role"] for slot in slots if slot["dark"]] == ["logo_dark", "icon_dark"]

    def test_the_mascot_keeps_several_reference_images_and_never_becomes_the_apps_logo(self, owner, workspace, profile):
        first, second = _image(workspace, "acenando.png"), _image(workspace, "sentado.png")
        ids = f"{first.id},{second.id}"
        assert owner.post(_url("asset_add", workspace, role="mascot"), {"asset": ids}).status_code == 204
        assert owner.post(_url("asset_add", workspace, role="icon_dark"), {"asset": str(first.id)}).status_code == 204

        page = owner.get(_url("index", workspace), {"tab": "visual"})
        assert [image["name"] for image in page.context["mascot_images"]] == ["acenando.png", "sentado.png"]
        workspace.refresh_from_db()
        assert not workspace.icon

    def test_another_brands_image_and_what_is_not_an_image_are_refused(
        self, owner, workspace, other_workspace, profile
    ):
        theirs = _image(other_workspace)
        video = _image(workspace, "v.mp4", MediaAsset.MediaType.VIDEO)
        for asset in (theirs, video):
            response = owner.post(_url("asset_add", workspace, role="logo"), {"asset": str(asset.id)})
            assert _tone(response) == "error"
        assert _tone(owner.post(_url("asset_add", workspace, role="banner"), {"asset": str(video.id)})) == "error"
        assert not profile.assets.exists()

    def test_the_list_of_images_stops_at_its_limit(self, owner, workspace, profile):
        limit = services.ASSET_LIMITS["logo"]
        images = [_image(workspace, f"{number}.png") for number in range(limit + 2)]
        owner.post(_url("asset_add", workspace, role="logo"), {"asset": ",".join(str(image.id) for image in images)})
        assert profile.assets.filter(role="logo").count() == limit
        response = owner.post(_url("asset_add", workspace, role="logo"), {"asset": str(images[-1].id)})
        assert _tone(response) == "error"

    def test_another_brands_link_cannot_be_removed(self, owner, workspace, other_workspace):
        link = BrandProfileAsset.objects.create(
            profile=services.profile_for(other_workspace), asset=_image(other_workspace), role="logo"
        )
        assert owner.post(_url("asset_remove", workspace, link_id=link.id)).status_code == 404
        assert BrandProfileAsset.objects.filter(pk=link.pk).exists()

    def test_a_persona_gets_a_photo_of_its_own_brand_only(self, owner, workspace, other_workspace, profile):
        persona = BrandPersona.objects.create(profile=profile, name="Marina")
        url = _url("persona_photo", workspace, item_id=persona.id)
        assert _tone(owner.post(url, {"asset": str(_image(other_workspace).id)})) == "error"
        persona.refresh_from_db()
        assert persona.photo is None

        mine = _image(workspace)
        assert owner.post(url, {"asset": str(mine.id)}).status_code == 204
        persona.refresh_from_db()
        assert persona.photo == mine
        assert services.persona_photos(profile, [persona]) == {persona.id: mine.file.url}

        assert owner.post(url).status_code == 204
        persona.refresh_from_db()
        assert persona.photo is None


@pytest.mark.django_db
class TestMascot:
    """The mascot as a character: who it is, its lists of traits, phrases, poses and series, for people and agents."""

    def test_reading_the_page_does_not_create_it_and_the_first_save_does(self, owner, workspace, profile):
        page = owner.get(_url("index", workspace), {"tab": "visual"})
        assert page.context["mascot_exists"] is False
        assert not BrandMascot.objects.exists()

        data = {
            "name": "Moti",
            "tagline": "O curioso oficial",
            "concept": "Curioso por natureza.",
            "mania": "Perguntar",
        }
        assert owner.post(_url("card_edit", workspace, card="mascot"), data).status_code == 204

        mascot = BrandMascot.objects.get(profile=profile)
        assert (mascot.name, mascot.tagline, mascot.mania) == ("Moti", "O curioso oficial", "Perguntar")
        page = owner.get(_url("index", workspace), {"tab": "visual"}).content.decode()
        assert "O curioso oficial" in page
        assert _url("mascot_edit", workspace) in page

    def test_the_mascots_window_saves_every_section_at_once(self, owner, workspace, profile):
        url = _url("mascot_edit", workspace)
        window = owner.get(url).content.decode()
        for section in MASCOT_FORMS:
            assert f'name="{section}-' in window

        data = {
            "mascot-name": "Moti",
            "mascot-concept": "Curioso por natureza.",
            "mascot_traits-name_1": "Curioso",
            "mascot_traits-example_1": "Mas por quê?",
            "mascot_traits-name_2": "Irônico",
            "mascot_flaws-name_1": "Pergunta demais",
            "mascot_humor-name_1": "Ironia inteligente",
            "mascot_humor-humor_avoid": "Humor agressivo\nPiada interna",
            "mascot_voice-signature_phrase": "Só estou perguntando...",
            "mascot_voice-situation_1": "Descobriu algo",
            "mascot_voice-phrase_1": "Interessante!",
            "mascot_looks-usage": "De corpo inteiro",
            "mascot_looks-name_1": "Curioso",
            "mascot_series-name_1": "Moti investiga",
            "mascot_series-examples_1": "Um\nDois",
        }
        assert owner.post(url, data).status_code == 204

        mascot = BrandMascot.objects.get(profile=profile)
        assert (mascot.name, mascot.concept) == ("Moti", "Curioso por natureza.")
        assert mascot.traits == [
            {"name": "Curioso", "description": "", "example": "Mas por quê?"},
            {"name": "Irônico", "description": "", "example": ""},
        ]
        assert [flaw["name"] for flaw in mascot.flaws] == ["Pergunta demais"]
        assert [kind["name"] for kind in mascot.humor] == ["Ironia inteligente"]
        assert mascot.humor_avoid == ["Humor agressivo", "Piada interna"]
        assert mascot.signature_phrase == "Só estou perguntando..."
        assert mascot.phrases == [{"situation": "Descobriu algo", "phrase": "Interessante!"}]
        assert mascot.usage == "De corpo inteiro"
        assert mascot.expressions == [{"name": "Curioso", "pose": "", "asset_id": ""}]
        assert mascot.series[0]["examples"] == ["Um", "Dois"]

    def test_the_mascots_window_writes_nothing_when_one_section_is_refused(self, owner, workspace, profile):
        mascot = services.mascot_for(profile)
        mascot.name = "Antigo"
        mascot.traits = [{"name": "Antigo", "description": "", "example": ""}]
        mascot.save()

        data = {"mascot-name": "Moti", "mascot_traits-name_1": "Curioso", "mascot_flaws-description_1": "Sem nome"}
        response = owner.post(_url("mascot_edit", workspace), data)

        assert response.status_code == 200
        assert response.context["form"].focus_section() == "mascot_flaws"
        mascot.refresh_from_db()
        assert mascot.name == "Antigo"
        assert mascot.traits == [{"name": "Antigo", "description": "", "example": ""}]
        assert mascot.flaws == []

    def test_the_mascots_window_opens_on_the_section_asked_for_with_its_lists_ready_to_grow(self, owner, workspace):
        url = _url("mascot_edit", workspace)

        form = owner.get(url, {"section": "mascot_humor"}).context["form"]
        assert form.focus_section() == "mascot_humor"
        # An empty list shows no line until one is added; every line is in the window, to be uncovered.
        humor = form.forms["mascot_humor"]
        assert [line["open"] for line in humor.lines()] == [False] * humor.limit

        assert owner.get(url, {"section": "x'] *"}).context["form"].focus_section() == ""
        assert owner.get(url).context["form"].focus_section() == ""

    def test_another_brands_mascot_is_out_of_reach(self, owner, other_workspace):
        url = _url("mascot_edit", other_workspace)
        assert owner.get(url).status_code in (403, 404)
        assert owner.post(url, {"mascot_traits-name_1": "Invasão"}).status_code in (403, 404)
        assert not BrandMascot.objects.exists()

    def test_a_list_keeps_its_filled_lines_and_refuses_one_without_a_name(self, owner, workspace, profile):
        url = _url("card_edit", workspace, card="mascot_traits")
        data = {
            "name_1": "Curioso",
            "description_1": "Quer saber tudo  \r\n\r\nE pergunta de novo ",
            "example_1": "Mas por quê?",
            "name_3": "Irônico",
        }
        assert owner.post(url, data).status_code == 204
        assert services.mascot_for(profile).traits == [
            {"name": "Curioso", "description": "Quer saber tudo\n\nE pergunta de novo", "example": "Mas por quê?"},
            {"name": "Irônico", "description": "", "example": ""},
        ]

        response = owner.post(url, {"description_1": "Sem nome"})
        assert response.status_code == 200
        assert len(services.mascot_for(profile).traits) == 2

    def test_an_expression_points_only_to_one_of_the_mascots_images(self, owner, workspace, other_workspace, profile):
        mine = _image(workspace, "curioso.png")
        BrandProfileAsset.objects.create(profile=profile, asset=mine, role="mascot")
        url = _url("card_edit", workspace, card="mascot_looks")

        theirs = _image(other_workspace)
        assert owner.post(url, {"name_1": "Curioso", "asset_id_1": str(theirs.id)}).status_code == 200
        data = {"usage": "De corpo inteiro", "name_1": "Curioso", "pose_1": "Mão no queixo", "asset_id_1": str(mine.id)}
        assert owner.post(url, data).status_code == 204

        mascot = services.mascot_for(profile)
        assert mascot.expressions == [{"name": "Curioso", "pose": "Mão no queixo", "asset_id": str(mine.id)}]
        agents = services.profile_for_agents(profile)["mascot"]
        assert agents["expressions"][0]["image"]["media_id"] == str(mine.id)
        assert agents["how_to_show"] == "De corpo inteiro"

    def test_an_agent_proposes_a_whole_list_which_replaces_the_current_one(self, workspace, profile, user):
        mascot = services.mascot_for(profile)
        mascot.phrases = [{"situation": "Antiga", "phrase": "Sai"}]
        mascot.save()
        phrases = [
            {"situation": "Descobriu algo", "phrase": "Interessante... muito interessante!"},
            {"situation": "Quer ajudar", "phrase": "Vamos resolver isso juntos?"},
        ]

        suggestion = suggestions.propose(
            profile, "mascot_voice", {"signature_phrase": "Só estou perguntando...", "phrases": phrases}
        )
        assert suggestions.accept(suggestion, user).is_valid()

        mascot.refresh_from_db()
        assert mascot.phrases == phrases
        assert mascot.signature_phrase == "Só estou perguntando..."

    def test_an_agents_list_past_its_limits_is_refused(self, workspace, profile):
        with pytest.raises(services.ProfileError, match="4"):
            suggestions.propose(profile, "mascot_flaws", {"flaws": [{"name": f"Defeito {n}"} for n in range(5)]})
        series = [{"name": "Só estou perguntando", "examples": ["Um", "Dois", "Três", "Quatro"]}]
        with pytest.raises(services.ProfileError, match="examples_1"):
            suggestions.propose(profile, "mascot_series", {"series": series})

    def test_agents_read_the_whole_character(self, workspace, profile):
        mascot = services.mascot_for(profile)
        mascot.name, mascot.signature_phrase = "Moti", "Só estou perguntando..."
        mascot.traits = [{"name": "Curioso", "description": "Quer saber tudo", "example": "Mas por quê?"}]
        mascot.humor_avoid = ["Humor agressivo"]
        mascot.series = [
            {"name": "Moti investiga", "description": "", "examples": ["Investigação iniciada"], "objective": ""}
        ]
        mascot.save()

        agents = services.profile_for_agents(profile)["mascot"]

        assert (agents["name"], agents["signature_phrase"]) == ("Moti", "Só estou perguntando...")
        assert agents["traits"][0]["example"] == "Mas por quê?"
        assert agents["humor_avoid"] == ["Humor agressivo"]
        assert agents["series"][0]["examples"] == ["Investigação iniciada"]
        assert agents["how_to_use"]
        reference = suggestions.sections_reference()
        assert "mascot_traits" in reference and "phrases [list: up to 15 objects" in reference


@pytest.mark.django_db
def test_agents_read_every_image_of_the_profile_and_the_mascot(workspace, other_workspace, profile, settings):
    """Logos, variations, references, the mascot and the personas' photos reach agents with a downloadable address."""
    settings.APP_URL = "https://app.example.com"
    light, variation, reference, mascot, face = (
        _image(workspace, name) for name in ("claro.png", "variacao.png", "ref.png", "pipo.png", "marina.png")
    )
    for asset, role in ((light, "logo_light"), (variation, "logo"), (reference, "reference"), (mascot, "mascot")):
        BrandProfileAsset.objects.create(profile=profile, asset=asset, role=role)
    # A link to another brand's image never reaches this brand's agents.
    BrandProfileAsset.objects.create(profile=profile, asset=_image(other_workspace, "deles.png"), role="mascot")
    BrandPersona.objects.create(profile=profile, name="Marina", photo=face)
    BrandMascot.objects.create(profile=profile, name="Pipo", usage="Sempre sorrindo")

    agents = services.profile_for_agents(services.profile_for(workspace))

    visual, pipo = agents["visual"], agents["mascot"]
    assert [(logo["version"], logo["media_id"]) for logo in visual["logos"]] == [("logo_light", str(light.id))]
    assert visual["logos"][0]["use"]
    assert visual["missing_logo_versions"] == ["logo_dark", "icon", "icon_dark"]
    assert [image["media_id"] for image in visual["logo_variations"]] == [str(variation.id)]
    assert [image["media_id"] for image in visual["reference_images"]] == [str(reference.id)]
    assert (pipo["name"], pipo["how_to_show"]) == ("Pipo", "Sempre sorrindo")
    assert pipo["how_to_fill"]["sections"]["mascot_traits"] == "traits (list of {name, description, example})"
    assert set(pipo["how_to_fill"]["sections"]) == {section for section in CARD_FORMS if section.startswith("mascot")}
    assert [image["filename"] for image in pipo["images"]] == ["pipo.png"]
    assert pipo["images"][0]["url"].startswith("https://app.example.com/")
    assert agents["personas"][0]["photo"]["media_id"] == str(face.id)
    assert visual["images_note"]


@pytest.mark.django_db
class TestSuggestions:
    def test_a_proposal_waits_and_writes_nothing(self, profile):
        suggestion = suggestions.propose(
            profile, "tone", {"formality": 2, "words_use": ["quentinho", "fresco"]}, reason="Do site", source="Claude"
        )
        profile.refresh_from_db()
        assert (profile.formality, profile.words_use) == (None, [])
        assert suggestion.status == Status.PENDING
        row = suggestions.pending(profile)[0]
        assert row["suggestion"] == suggestion
        assert [field["value"] for field in row["fields"]] == ["2", "quentinho, fresco"]

    @pytest.mark.parametrize(
        "section, values",
        [
            ("nonsense", {"a": "b"}),
            ("offer", {}),
            ("offer", {"unknown_field": "x"}),
            ("link", {"default_link": "javascript:alert(1)"}),
            ("objective", {"objective": "world_domination"}),
            ("palette", {"color_1": "red"}),
            ("offering", {"description": "Sem nome"}),
        ],
    )
    def test_what_the_page_would_refuse_is_refused(self, profile, section, values):
        with pytest.raises(services.ProfileError):
            suggestions.propose(profile, section, values)
        assert not profile.suggestions.exists()

    def test_the_waiting_list_has_a_limit(self, profile):
        for number in range(suggestions.MAX_PENDING):
            suggestions.propose(profile, "offer", {"offer_summary": f"Pães {number}"})
        with pytest.raises(services.ProfileError):
            suggestions.propose(profile, "offer", {"offer_summary": "Mais um"})

    def test_accepting_changes_only_the_fields_proposed(self, owner, workspace, profile, user):
        profile.words_avoid = ["barato"]
        profile.tone_traits = ["Caseira"]
        profile.save()
        suggestion = suggestions.propose(profile, "tone", {"words_use": ["quentinho"]})
        response = owner.post(_url("suggestion_accept", workspace, suggestion_id=suggestion.id))
        assert response.status_code == 204 and _tone(response) == "success"
        profile.refresh_from_db()
        suggestion.refresh_from_db()
        assert profile.words_use == ["quentinho"]
        assert (profile.words_avoid, profile.tone_traits) == (["barato"], ["Caseira"])
        assert (suggestion.status, suggestion.decided_by) == (Status.ACCEPTED, user)
        # Answered once: it is no longer there to answer again.
        assert owner.post(_url("suggestion_accept", workspace, suggestion_id=suggestion.id)).status_code == 404

    def test_accepting_an_item_adds_it(self, owner, workspace, profile):
        suggestion = suggestions.propose(
            profile, "persona", {"name": "Marina", "knowledge": "beginner", "pains": ["Falta de tempo"]}
        )
        assert owner.post(_url("suggestion_accept", workspace, suggestion_id=suggestion.id)).status_code == 204
        persona = profile.personas.get()
        assert (persona.name, persona.knowledge, persona.pains) == ("Marina", "beginner", ["Falta de tempo"])

    def test_it_can_be_changed_before_accepting(self, owner, workspace, profile):
        suggestion = suggestions.propose(profile, "differentiator", {"differentiator": "Pão quente"})
        url = _url("suggestion_review", workspace, suggestion_id=suggestion.id)
        window = owner.get(url)
        assert window.status_code == 200 and "Pão quente" in window.content.decode()
        assert owner.post(url, {"differentiator": "Pão quente o dia todo"}).status_code == 204
        profile.refresh_from_db()
        suggestion.refresh_from_db()
        assert profile.differentiator == "Pão quente o dia todo"
        assert suggestion.status == Status.ACCEPTED

    def test_one_that_no_longer_fits_stays_waiting(self, owner, workspace, profile):
        suggestion = suggestions.propose(profile, "reference", {"title": "Fornada", "body": "Saiu pão!"})
        for number in range(services.MAX_REFERENCE_TEXTS):
            BrandReferenceText.objects.create(profile=profile, title=f"Texto {number}", body="Corpo")
        response = owner.post(_url("suggestion_accept", workspace, suggestion_id=suggestion.id))
        assert _tone(response) == "error"
        suggestion.refresh_from_db()
        assert suggestion.status == Status.PENDING
        assert profile.reference_texts.count() == services.MAX_REFERENCE_TEXTS

    def test_dismissing_writes_nothing(self, owner, workspace, profile):
        suggestion = suggestions.propose(profile, "offer", {"offer_summary": "Pães"})
        assert owner.post(_url("suggestion_dismiss", workspace, suggestion_id=suggestion.id)).status_code == 204
        profile.refresh_from_db()
        suggestion.refresh_from_db()
        assert profile.offer_summary == ""
        assert suggestion.status == Status.DISMISSED
        assert suggestions.pending(profile) == []

    def test_another_brands_suggestion_is_out_of_reach(self, owner, workspace, other_workspace):
        theirs = services.profile_for(other_workspace)
        suggestion = suggestions.propose(theirs, "offer", {"offer_summary": "Deles"})
        for name in ("suggestion_accept", "suggestion_review", "suggestion_dismiss"):
            assert owner.post(_url(name, workspace, suggestion_id=suggestion.id)).status_code == 404
        suggestion.refresh_from_db()
        theirs.refresh_from_db()
        assert suggestion.status == Status.PENDING
        assert theirs.offer_summary == ""


@pytest.mark.django_db
class TestWhatAgentsRead:
    def test_an_expired_focus_and_proofs_not_to_cite_are_left_out(self, workspace, profile):
        profile.focus = "Lançamento de inverno"
        profile.focus_until = timezone.localdate() - timedelta(days=1)
        profile.save()
        BrandProof.objects.create(profile=profile, text="500 clientes por semana")
        BrandProof.objects.create(profile=profile, text="Fornecemos para o Hotel X", can_cite=False)
        BrandOffer.objects.create(profile=profile, name="Cesta", price_policy="none", price_text="R$ 100")
        payload = services.profile_for_agents(profile)
        assert payload["current_focus"] == ""
        assert [proof["text"] for proof in payload["proofs"]] == ["500 clientes por semana"]
        assert payload["offers"][0]["price"] == ""
        assert payload["missing_essentials"] == list(services.ESSENTIALS)
        json.dumps(payload)


@pytest.mark.django_db
class TestReviewReminder:
    def _people(self, workspace, organization):
        from apps.accounts.models import User

        people = {}
        for role in (Role.OWNER, Role.MANAGER, Role.EDITOR):
            person = User.objects.create_user(
                email=f"{role}@example.com", password="x", name=role, tos_accepted_at=timezone.now()
            )
            WorkspaceMembership.objects.create(user=person, workspace=workspace, workspace_role=role)
            people[role] = person
        return people

    def _reminders(self):
        return Notification.objects.filter(event_type=EventType.BRAND_PROFILE_REVIEW_DUE)

    def test_owners_and_managers_are_told_once_per_review(self, workspace, organization, profile):
        people = self._people(workspace, organization)
        now = timezone.now()
        assert services.send_review_reminders(now) == 0  # never reviewed: nothing is due

        profile.reviewed_at = now - services.REVIEW_INTERVAL - timedelta(days=1)
        profile.save()
        assert services.send_review_reminders(now) == 2
        assert set(self._reminders().values_list("user_id", flat=True)) == {
            people[Role.OWNER].id,
            people[Role.MANAGER].id,
        }
        assert str(workspace.id) in self._reminders().first().data["action_url"]
        assert services.send_review_reminders(now + timedelta(days=1)) == 0

        # Reviewed again: the next due date earns its own reminder.
        profile.refresh_from_db()
        profile.reviewed_at = now + timedelta(days=2)
        profile.save()
        assert services.send_review_reminders(now + timedelta(days=3)) == 0
        assert services.send_review_reminders(profile.reviewed_at + services.REVIEW_INTERVAL) == 2

    def test_a_recent_review_or_an_archived_brand_gets_none(self, workspace, organization, other_workspace, profile):
        self._people(workspace, organization)
        now = timezone.now()
        profile.reviewed_at = now - timedelta(days=10)
        profile.save()
        archived = services.profile_for(other_workspace)
        archived.reviewed_at = now - services.REVIEW_INTERVAL - timedelta(days=1)
        archived.save()
        other_workspace.is_archived = True
        other_workspace.save()
        assert services.send_review_reminders(now) == 0
        assert not self._reminders().exists()


def test_only_a_typeface_the_app_serves_reaches_the_page_style(profile):
    profile.heading_font, profile.body_font = "poppins", "Minha'; background: url(x)"

    specimens = services.type_specimens(profile)

    assert specimens["heading"]["stack"].startswith("'Poppins'")
    assert {face["family"] for face in specimens["faces"]} == {"Poppins"}
    assert specimens["body"] == {"name": "Minha'; background: url(x)", "stack": ""}


def test_the_brand_card_keeps_the_founding_year_and_the_team_and_agents_read_them(owner, workspace, profile):
    url = _url("card_edit", workspace, card="brand")
    fields = {
        "name": "Padaria Ana",
        "timezone": "America/Sao_Paulo",
        "category": "Padaria",
        "description": "Pães todo dia.",
        "service_area": "Curitiba",
        "about": "",
    }

    response = owner.post(url, {**fields, "founded_year": "2019", "team_size": "5 a 10 pessoas"})

    assert response.status_code == 204
    profile.refresh_from_db()
    assert (profile.founded_year, profile.team_size) == (2019, "5 a 10 pessoas")
    brand = services.profile_for_agents(profile)["brand"]
    assert (brand["founded_year"], brand["team_size"]) == (2019, "5 a 10 pessoas")

    refused = owner.post(url, {**fields, "founded_year": str(timezone.localdate().year + 1), "team_size": ""})

    assert refused.status_code == 200
    profile.refresh_from_db()
    assert profile.founded_year == 2019


def test_the_brand_card_changes_the_name_the_time_zone_and_the_segments(owner, user, workspace, profile):
    bakeries, pets = (DateSegment.objects.create(name=name) for name in ("Padarias de teste", "Pets de teste"))
    retired = DateSegment.objects.create(name="Fora de linha", is_active=False)
    WorkspaceDateSegment.objects.create(workspace=workspace, segment=pets)
    url = _url("card_edit", workspace, card="brand")
    window = owner.get(url).content.decode()
    assert 'value="Padaria Ana"' in window and "Padarias de teste" in window and "Fora de linha" not in window

    data = {"name": "Padaria da Ana", "timezone": "America/Manaus", "segments": [str(bakeries.id)], "about": ""}
    assert owner.post(url, data).status_code == 204
    workspace.refresh_from_db()
    assert (workspace.name, workspace.timezone) == ("Padaria da Ana", "America/Manaus")
    assert services.brand_facts(workspace) == {"timezone": "Manaus (UTC-4)", "segments": ["Padarias de teste"]}

    # A brand needs a name, a time zone that exists and segments that are on offer.
    for wrong in ({"name": ""}, {"timezone": "Mars/Olympus"}, {"segments": [str(retired.id)]}):
        assert owner.post(url, {**data, **wrong}).status_code == 200
    workspace.refresh_from_db()
    assert workspace.name == "Padaria da Ana"

    # A suggestion that names one field leaves the name, the time zone and the segments as they are.
    suggestion = suggestions.propose(profile, "brand", {"category": "Padaria"})
    assert suggestions.accept(suggestion, user).is_valid()
    workspace.refresh_from_db()
    assert (workspace.name, workspace.timezone) == ("Padaria da Ana", "America/Manaus")
    assert services.brand_facts(workspace)["segments"] == ["Padarias de teste"]


def test_the_logo_across_the_app_follows_the_profiles_icon_then_its_light_version(owner, workspace, profile):
    light, icon = _image(workspace, "claro.png", size=(1200, 600)), _image(workspace, "icone.png")
    dark = _image(workspace, "escuro.png")

    assert owner.post(_url("asset_add", workspace, role="logo_dark"), {"asset": str(dark.id)}).status_code == 204
    workspace.refresh_from_db()
    assert not workspace.icon

    assert owner.post(_url("asset_add", workspace, role="logo_light"), {"asset": str(light.id)}).status_code == 204
    workspace.refresh_from_db()
    with Image.open(workspace.icon) as copy:
        assert copy.format == "PNG" and copy.size == (512, 256)

    assert owner.post(_url("asset_add", workspace, role="icon"), {"asset": str(icon.id)}).status_code == 204
    workspace.refresh_from_db()
    with Image.open(workspace.icon) as copy:
        assert copy.size == (4, 4)

    link = BrandProfileAsset.objects.get(profile=profile, role="icon")
    assert owner.post(_url("asset_remove", workspace, link_id=link.id)).status_code == 204
    workspace.refresh_from_db()
    with Image.open(workspace.icon) as copy:
        assert copy.size == (512, 256)

    link = BrandProfileAsset.objects.get(profile=profile, role="logo_light")
    assert owner.post(_url("asset_remove", workspace, link_id=link.id)).status_code == 204
    workspace.refresh_from_db()
    assert not workspace.icon


def test_an_image_that_cannot_be_read_does_not_become_the_logo(owner, workspace, profile):
    broken = _image(workspace, "quebrada.png")
    broken.file.save("quebrada.png", SimpleUploadedFile("quebrada.png", b"not an image"))

    response = owner.post(_url("asset_add", workspace, role="icon"), {"asset": str(broken.id)})

    assert _tone(response) == "error"
    assert not BrandProfileAsset.objects.filter(profile=profile, role="icon").exists()
    workspace.refresh_from_db()
    assert not workspace.icon


def test_the_general_settings_point_to_the_profile(owner, workspace):
    page = owner.get(reverse("workspaces:settings", kwargs={"workspace_id": workspace.id})).content.decode()
    assert _url("index", workspace) in page
    assert 'name="timezone"' not in page and 'name="icon"' not in page


def test_the_pillars_window_lists_only_this_brands_categories(owner, workspace, other_workspace):
    ContentCategory.objects.create(workspace=workspace, name="Dicas")
    ContentCategory.objects.create(workspace=other_workspace, name="Segredo")
    window = owner.get(_url("pillars", workspace)).content.decode()
    assert 'value="Dicas"' in window and "Segredo" not in window
    # Another brand of the organization, where this person is not a member.
    assert owner.get(_url("pillars", other_workspace)).status_code in (403, 404)


def test_the_pillars_window_is_for_who_edits_the_profile(client, workspace, org_owner, user):
    WorkspaceMembership.objects.create(user=user, workspace=workspace, workspace_role=Role.VIEWER)
    client.force_login(user)
    assert client.get(_url("pillars", workspace)).status_code == 403


def test_a_pillar_with_a_name_the_brand_already_uses_is_refused(owner, workspace):
    first = ContentCategory.objects.create(workspace=workspace, name="Dicas")
    second = ContentCategory.objects.create(workspace=workspace, name="Bastidores")
    routes = {"workspace_id": workspace.id}
    created = owner.post(reverse("composer:category_create", kwargs=routes), {"name": "dicas", "color": "#112233"})
    renamed = owner.post(
        reverse("composer:category_edit", kwargs={**routes, "category_id": second.id}),
        {"name": "Dicas", "color": "#112233"},
    )
    assert (_tone(created), _tone(renamed)) == ("error", "error")
    assert ContentCategory.objects.filter(workspace=workspace).count() == 2
    # Saving a category under its own name changes its colour.
    kept = owner.post(
        reverse("composer:category_edit", kwargs={**routes, "category_id": first.id}),
        {"name": "Dicas", "color": "#112233"},
    )
    first.refresh_from_db()
    assert kept.status_code == 204 and first.color == "#112233"
