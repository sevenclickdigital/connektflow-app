"""The profile beyond its essentials: the lists, the gallery images, agents' suggestions and the review reminder."""

import json
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.brand_profile import services, suggestions
from apps.brand_profile.forms import ITEM_FORMS
from apps.brand_profile.models import (
    BrandOffer,
    BrandPersona,
    BrandProfileAsset,
    BrandProfileSuggestion,
    BrandProof,
    BrandReferenceText,
)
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


def _image(workspace, name="foto.png", media_type=MediaAsset.MediaType.IMAGE):
    return MediaAsset.objects.create(
        organization=workspace.organization,
        workspace=workspace,
        file=SimpleUploadedFile(name, b"x"),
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
            "typography": {"heading_font": "Fraunces", "body_font": "Inter"},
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
            "price_policy": "range",
            "price_text": "R$ 80 a 120",
            "objections": "É caro\nNão entrega",
        }
        assert owner.post(_url("item_add", workspace, kind="offering"), data).status_code == 204
        offer = profile.offers.get()
        assert offer.objections == ["É caro", "Não entrega"]

        edit = owner.post(_url("item_edit", workspace, kind="offering", item_id=offer.id), {**data, "name": "Cesta"})
        assert edit.status_code == 204
        offer.refresh_from_db()
        assert offer.name == "Cesta"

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
        assert copy.pk != offer.pk and copy.objections == ["É caro"] and copy.position == 1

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
