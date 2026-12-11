"""The brand profile: who reads and writes it, what each card accepts and what counts as complete."""

import json
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone, translation

from apps.accounts.models import User
from apps.brand_profile import services, suggestions
from apps.brand_profile.forms import GUIDELINES_STARTER, GuidelinesForm, text_lines
from apps.brand_profile.models import BrandProfile, BrandReferenceText
from apps.calendar.models import CustomCalendarEvent
from apps.composer.models import Post
from apps.members.models import WorkspaceMembership
from apps.workspaces.models import Workspace

Role = WorkspaceMembership.WorkspaceRole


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
    return _member(client, user, workspace, Role.OWNER)


def _url(name, workspace, **kwargs):
    return reverse(f"brand_profile:{name}", kwargs={"workspace_id": workspace.id, **kwargs})


def _save(client, workspace, card, data):
    return client.post(_url("card_edit", workspace, card=card), data, HTTP_HX_REQUEST="true")


def _toast(response):
    return json.loads(response.headers["HX-Trigger"])


@pytest.mark.django_db
class TestAccess:
    def test_the_page_opens_and_creates_the_brands_profile(self, owner, workspace):
        response = owner.get(_url("index", workspace))
        assert response.status_code == 200
        assert BrandProfile.objects.filter(workspace=workspace).count() == 1

    def test_a_client_does_not_see_the_profile(self, client, workspace, org_owner, user):
        _member(client, user, workspace, Role.CLIENT)
        assert client.get(_url("index", workspace)).status_code == 403

    @pytest.mark.parametrize("role", [Role.EDITOR, Role.CONTRIBUTOR, Role.VIEWER])
    def test_the_team_reads_but_only_owners_and_managers_write(self, client, workspace, org_owner, user, role):
        _member(client, user, workspace, role)
        page = client.get(_url("index", workspace))
        assert page.status_code == 200
        assert "brand-profile-window" not in page.content.decode()

        assert client.get(_url("card_edit", workspace, card="offer")).status_code == 403
        assert _save(client, workspace, "offer", {"offer_summary": "Pães"}).status_code == 403
        assert client.post(_url("item_add", workspace, kind="reference"), {"body": "Texto"}).status_code == 403
        assert client.post(_url("mark_reviewed", workspace)).status_code == 403
        assert services.profile_for(workspace).offer_summary == ""

    def test_a_manager_writes(self, client, workspace, org_owner, user):
        _member(client, user, workspace, Role.MANAGER)
        assert _save(client, workspace, "offer", {"offer_summary": "Pães"}).status_code == 204

    def test_another_brands_profile_is_out_of_reach(self, owner, other_workspace):
        assert owner.get(_url("index", other_workspace)).status_code in (403, 404)
        assert _save(owner, other_workspace, "offer", {"offer_summary": "Invasão"}).status_code in (403, 404)
        assert not BrandProfile.objects.filter(workspace=other_workspace).exists()

    def test_another_brands_reference_text_cannot_be_changed_or_removed(self, owner, workspace, other_workspace):
        theirs = BrandReferenceText.objects.create(
            profile=services.profile_for(other_workspace), title="Deles", body="Texto deles"
        )
        edit = owner.post(
            _url("item_edit", workspace, kind="reference", item_id=theirs.id), {"title": "Meu", "body": "Meu"}
        )
        assert edit.status_code == 404
        assert owner.post(_url("item_delete", workspace, kind="reference", item_id=theirs.id)).status_code == 404
        theirs.refresh_from_db()
        assert theirs.title == "Deles"

    def test_an_unknown_card_does_not_exist(self, owner, workspace):
        assert owner.get(_url("card_edit", workspace, card="references")).status_code == 404


@pytest.mark.django_db
class TestCards:
    def test_a_save_answers_with_a_toast_and_the_refresh_event(self, owner, workspace):
        response = _save(owner, workspace, "differentiator", {"differentiator": "Pão quente o dia todo"})
        assert response.status_code == 204
        trigger = _toast(response)
        assert trigger["showToast"]["tone"] == "success"
        assert trigger["brandProfileChanged"] is True
        assert services.profile_for(workspace).differentiator == "Pão quente o dia todo"

    def test_the_brand_card_writes_the_brands_own_description(self, owner, workspace):
        _save(
            owner,
            workspace,
            "brand",
            {
                "name": "Padaria Ana",
                "timezone": "America/Sao_Paulo",
                "category": "Padaria",
                "description": "Pães artesanais.",
                "about": "",
            },
        )
        workspace.refresh_from_db()
        assert workspace.description == "Pães artesanais."
        assert services.profile_for(workspace).category == "Padaria"

    def test_the_tone_joins_ticked_and_typed_traits_and_cleans_the_words(self, owner, workspace):
        response = _save(
            owner,
            workspace,
            "tone",
            {
                "tone_traits": ["Amigável"],
                "other_traits": "Caseira, caseira",
                "formality": "2",
                "treatment": "voce",
                "emoji_use": "little",
                "words_use": "quentinho,  feito à mão\nfresco",
                "words_avoid": "barato; barato",
            },
        )
        assert response.status_code == 204
        profile = services.profile_for(workspace)
        assert profile.tone_traits == ["Amigável", "Caseira"]
        assert profile.formality == 2
        assert profile.words_use == ["quentinho", "feito à mão", "fresco"]
        assert profile.words_avoid == ["barato"]

    def test_more_traits_than_the_voice_can_hold_are_refused(self, owner, workspace):
        response = _save(owner, workspace, "tone", {"other_traits": "a, b, c, d, e, f"})
        assert response.status_code == 200
        assert services.profile_for(workspace).tone_traits == []

    def test_a_link_that_would_run_in_the_page_is_refused(self, owner, workspace):
        response = _save(owner, workspace, "link", {"default_link": "javascript:alert(1)"})
        assert response.status_code == 200
        assert services.profile_for(workspace).default_link == ""

    def test_the_link_gets_its_scheme_and_handles_become_addresses(self, owner, workspace):
        response = _save(
            owner,
            workspace,
            "link",
            {
                "default_link": "padariaana.com/contato",
                "instagram": "@padariaana",
                "whatsapp": "(43) 99999-0000",
                "other_label_1": "Cardápio",
                "other_url_1": "padariaana.com/cardapio",
                "other_label_2": "Sem endereço",
            },
        )
        assert response.status_code == 204
        profile = services.profile_for(workspace)
        assert profile.default_link == "https://padariaana.com/contato"
        links = {link["kind"]: link["url"] for link in services.contact_links(profile)}
        assert links == {
            "instagram": "https://instagram.com/padariaana",
            "whatsapp": "https://wa.me/43999990000",
            "other": "https://padariaana.com/cardapio",
        }
        agents = services.profile_for_agents(profile)
        assert "other" not in agents["contacts"]
        assert agents["other_links"] == [{"label": "Cardápio", "url": "https://padariaana.com/cardapio"}]

    def test_every_named_link_the_form_offers_is_kept(self, owner, workspace):
        limit = services.MAX_OTHER_LINKS
        data = {}
        for number in range(1, limit + 2):
            data[f"other_label_{number}"] = f"Página {number}"
            data[f"other_url_{number}"] = f"padariaana.com/pagina-{number}"

        assert _save(owner, workspace, "link", data).status_code == 204

        kept = services.profile_for(workspace).contacts["other"]
        assert limit >= 5
        assert [link["label"] for link in kept] == [f"Página {number}" for number in range(1, limit + 1)]

    def test_named_links_of_a_group_are_listed_together_after_the_ones_of_none(self, owner, workspace):
        data = {
            "other_group_1": " Landing pages ",
            "other_label_1": "Afiliados",
            "other_url_1": "padariaana.com/afiliados",
            "other_label_2": "Blog",
            "other_url_2": "padariaana.com/blog",
            "other_group_3": "Landing pages",
            "other_label_3": "Agências",
            "other_url_3": "padariaana.com/agencias",
        }

        assert _save(owner, workspace, "link", data).status_code == 204

        profile = services.profile_for(workspace)
        listed = [(link["group"], link["label"]) for link in services.contact_links(profile)]
        assert listed == [("", "Blog"), ("Landing pages", "Afiliados"), ("Landing pages", "Agências")]
        assert services.profile_for_agents(profile)["other_links"] == [
            {"label": "Afiliados", "url": "https://padariaana.com/afiliados", "group": "Landing pages"},
            {"label": "Blog", "url": "https://padariaana.com/blog"},
            {"label": "Agências", "url": "https://padariaana.com/agencias", "group": "Landing pages"},
        ]

    def test_agents_read_when_to_use_each_link_and_a_blank_kind_follows_the_suggestion(self, owner, workspace):
        data = {
            "default_link": "padariaana.com",
            "whatsapp": "(43) 99999-0000",
            "whatsapp_use": " Só para encomendas de bolo ",
            "instagram": "@padariaana",
            "tiktok_use": "Sem endereço, não é guardado",
            "other_label_1": "Formulário",
            "other_url_1": "padariaana.com/contato",
            "other_use_1": "Quando o conteúdo convida a pedir um orçamento",
            "other_label_2": "Blog",
            "other_url_2": "padariaana.com/blog",
        }

        assert _save(owner, workspace, "link", data).status_code == 204

        profile = services.profile_for(workspace)
        assert profile.contacts["uses"] == {"whatsapp": "Só para encomendas de bolo"}
        agents = services.profile_for_agents(profile)
        assert agents["contact_uses"] == {
            "instagram": str(services.CONTACT_USES["instagram"]),
            "whatsapp": "Só para encomendas de bolo",
        }
        assert agents["other_links"] == [
            {
                "label": "Formulário",
                "url": "https://padariaana.com/contato",
                "when_to_use": "Quando o conteúdo convida a pedir um orçamento",
            },
            {"label": "Blog", "url": "https://padariaana.com/blog"},
        ]
        assert agents["link_choice"]

    def test_every_kind_of_address_has_a_suggested_use(self):
        assert set(services.CONTACT_USES) == set(services.CONTACT_KINDS)

    def test_a_named_link_needs_a_name_and_a_safe_address(self, owner, workspace):
        for data in ({"other_url_1": "padariaana.com/blog"}, {"other_label_1": "Blog", "other_url_1": "javascript:x"}):
            assert _save(owner, workspace, "link", data).status_code == 200
        assert services.profile_for(workspace).contacts == {}

    def test_a_focus_without_text_keeps_no_end_date(self, owner, workspace):
        _save(owner, workspace, "objective", {"objective": "sales", "focus": "", "focus_until": "2030-01-01"})
        profile = services.profile_for(workspace)
        assert profile.objective == "sales"
        assert profile.focus_until is None


@pytest.mark.django_db
class TestReferenceTexts:
    def test_a_published_posts_caption_becomes_the_text(self, owner, workspace):
        post = Post.objects.create(
            workspace=workspace, title="Fornada", caption="Saiu pão quentinho!", published_at=timezone.now()
        )
        response = owner.post(_url("item_add", workspace, kind="reference"), {"post": str(post.id)})
        assert response.status_code == 204
        reference = BrandReferenceText.objects.get(profile__workspace=workspace)
        assert (reference.title, reference.body) == ("Fornada", "Saiu pão quentinho!")

    def test_another_brands_post_is_not_offered(self, owner, workspace, other_workspace):
        post = Post.objects.create(workspace=other_workspace, caption="Legenda alheia", published_at=timezone.now())
        response = owner.post(_url("item_add", workspace, kind="reference"), {"post": str(post.id)})
        assert response.status_code == 200
        assert not BrandReferenceText.objects.exists()

    def test_a_text_is_needed(self, owner, workspace):
        assert owner.post(_url("item_add", workspace, kind="reference"), {"title": "Vazio"}).status_code == 200
        assert not BrandReferenceText.objects.exists()

    def test_the_list_stops_at_its_limit(self, owner, workspace):
        profile = services.profile_for(workspace)
        for number in range(services.MAX_REFERENCE_TEXTS):
            BrandReferenceText.objects.create(profile=profile, title=f"Texto {number}", body="Corpo")
        response = owner.post(_url("item_add", workspace, kind="reference"), {"body": "Mais um"})
        assert response.status_code == 200
        assert profile.reference_texts.count() == services.MAX_REFERENCE_TEXTS
        # One already kept can still be changed.
        first = profile.reference_texts.first()
        edit = owner.post(
            _url("item_edit", workspace, kind="reference", item_id=first.id), {"title": "Novo", "body": "Corpo"}
        )
        assert edit.status_code == 204

    def test_a_text_is_removed(self, owner, workspace):
        reference = BrandReferenceText.objects.create(profile=services.profile_for(workspace), title="T", body="B")
        assert owner.post(_url("item_delete", workspace, kind="reference", item_id=reference.id)).status_code == 204
        assert not BrandReferenceText.objects.exists()


@pytest.mark.django_db
class TestEssentials:
    def test_an_empty_profile_has_nothing_done(self, workspace):
        cards = services.essentials(services.profile_for(workspace))
        assert [card["key"] for card in cards] == list(services.ESSENTIALS)
        assert services.completeness(cards) == {"done": 0, "total": 8, "percent": 0}

    def test_each_card_counts_once_its_required_part_is_written(self, workspace):
        workspace.description = "Pães artesanais."
        workspace.save()
        profile = services.profile_for(workspace)
        profile.category = "Padaria"
        profile.objective = "sales"
        profile.tone_traits = ["Caseira"]
        profile.save()
        BrandReferenceText.objects.create(profile=profile, title="Um", body="Texto")
        done = {card["key"] for card in services.essentials(profile) if card["done"]}
        assert done == {"brand", "objective", "tone"}

        BrandReferenceText.objects.create(profile=profile, title="Dois", body="Texto")
        cards = services.essentials(profile)
        assert services.completeness(cards) == {"done": 4, "total": 8, "percent": 50}

    def test_a_focus_past_its_last_day_no_longer_guides(self, workspace):
        profile = services.profile_for(workspace)
        today = timezone.localdate()
        profile.focus = "Lançamento"
        assert services.current_focus(profile) == "Lançamento"
        profile.focus_until = today
        assert services.current_focus(profile) == "Lançamento"
        profile.focus_until = today - timedelta(days=1)
        assert services.current_focus(profile) == ""

    def test_a_focus_does_not_guide_before_its_first_day(self, workspace):
        profile = services.profile_for(workspace)
        today = timezone.localdate()
        profile.focus = "Natal"
        profile.focus_from = today + timedelta(days=1)
        assert services.current_focus(profile) == ""
        profile.focus_from = today
        assert services.current_focus(profile) == "Natal"

    def test_a_focus_with_both_days_is_one_campaign_on_the_calendar(self, owner, workspace):
        other = Workspace.objects.create(name="Outra Marca", organization=workspace.organization)
        foreign = CustomCalendarEvent.objects.create(
            workspace=other, title="Alheia", start_date="2030-01-01", end_date="2030-01-02"
        )
        data = {"objective": "sales", "focus": "Natal", "focus_from": "2030-12-01", "focus_until": "2030-12-25"}
        _save(owner, workspace, "objective", data)
        campaign = CustomCalendarEvent.objects.get(workspace=workspace)
        assert (campaign.title, str(campaign.start_date), str(campaign.end_date)) == (
            "Natal",
            "2030-12-01",
            "2030-12-25",
        )
        assert services.profile_for(workspace).focus_event_id == campaign.id

        # Changing the focus changes the same campaign.
        _save(owner, workspace, "objective", {**data, "focus": "Natal 2030", "focus_until": "2030-12-26"})
        campaign.refresh_from_db()
        assert CustomCalendarEvent.objects.filter(workspace=workspace).count() == 1
        assert (campaign.title, str(campaign.end_date)) == ("Natal 2030", "2030-12-26")

        # A pointer to another brand's campaign is never followed.
        BrandProfile.objects.filter(workspace=workspace).update(focus_event=foreign)
        _save(owner, workspace, "objective", {**data, "focus": "Meu Natal"})
        foreign.refresh_from_db()
        assert foreign.title == "Alheia"

        # Without both days, or without a focus, the brand's campaign of the focus goes away.
        mine = services.profile_for(workspace).focus_event_id
        _save(owner, workspace, "objective", {"objective": "sales", "focus": "Meu Natal", "focus_until": "2030-12-25"})
        assert not CustomCalendarEvent.objects.filter(pk=mine).exists()
        assert services.profile_for(workspace).focus_event_id is None
        assert CustomCalendarEvent.objects.filter(pk=foreign.pk).exists()

    def test_a_focus_cannot_end_before_it_starts(self, owner, workspace):
        data = {"objective": "sales", "focus": "Natal", "focus_from": "2030-12-25", "focus_until": "2030-12-01"}
        assert _save(owner, workspace, "objective", data).status_code == 200
        assert services.profile_for(workspace).focus == ""
        assert not CustomCalendarEvent.objects.filter(workspace=workspace).exists()

    def test_the_objective_window_offers_the_coming_special_dates(self, owner, workspace):
        window = owner.get(_url("card_edit", workspace, card="objective"), HTTP_HX_REQUEST="true").content.decode()
        assert "data-date=" in window and 'name="focus_from"' in window

    def test_the_review_falls_due_after_its_interval(self, owner, workspace):
        assert services.review_state(services.profile_for(workspace)) == {
            "reviewed_at": None,
            "next_review_at": None,
            "due": False,
        }
        assert owner.post(_url("mark_reviewed", workspace)).status_code == 204
        profile = services.profile_for(workspace)
        state = services.review_state(profile)
        assert state["due"] is False
        assert state["next_review_at"] == profile.reviewed_at + services.REVIEW_INTERVAL
        later = profile.reviewed_at + services.REVIEW_INTERVAL
        assert services.review_state(profile, now=later)["due"] is True


@pytest.mark.django_db
def test_two_people_of_different_brands_keep_separate_profiles(client, organization, workspace, other_workspace):
    ana = User.objects.create_user(email="ana@example.com", password="x", name="Ana", tos_accepted_at=timezone.now())
    _member(client, ana, workspace, Role.OWNER)
    _save(client, workspace, "offer", {"offer_summary": "Pães"})
    assert services.profile_for(workspace).offer_summary == "Pães"
    assert not BrandProfile.objects.filter(workspace=other_workspace).exists()
    assert client.get(_url("index", other_workspace)).status_code in (403, 404)


@pytest.mark.parametrize("language", ["en-us", "pt-br"])
def test_the_standard_guidelines_text_fits_its_field_with_room_to_adjust(language):
    with translation.override(language):
        text = str(GUIDELINES_STARTER)

    assert len(text) <= BrandProfile._meta.get_field("guidelines").max_length - 100
    assert text_lines(text) <= GuidelinesForm.base_fields["guidelines"].widget.max_lines - 5


@pytest.mark.django_db
class TestLimits:
    """What goes past a field's limits is refused with the limit named, never cut away in silence."""

    def test_a_list_past_its_items_is_refused_and_nothing_is_kept(self, owner, workspace):
        themes = "\n".join(f"Tema {number}" for number in range(16))
        response = _save(owner, workspace, "themes", {"themes": themes})

        assert response.status_code == 200
        assert "15" in response.content.decode()
        assert services.profile_for(workspace).themes == []

    def test_an_item_past_its_characters_is_refused_not_cut(self, owner, workspace):
        response = _save(owner, workspace, "rules", {"extra_ctas": "Chame no WhatsApp " + "agora " * 10})

        assert response.status_code == 200
        assert services.profile_for(workspace).extra_ctas == []

    def test_a_list_within_its_limits_is_kept_trimmed_and_without_repeats(self, owner, workspace):
        assert _save(owner, workspace, "tone", {"words_use": "parceria,  resultado ; Parceria"}).status_code == 204
        assert services.profile_for(workspace).words_use == ["parceria", "resultado"]

    def test_a_text_past_its_lines_is_refused(self, owner, workspace):
        offer = "\n".join(f"- Produto {number}" for number in range(5))
        response = _save(owner, workspace, "offer", {"offer_summary": offer})

        assert response.status_code == 200
        assert services.profile_for(workspace).offer_summary == ""
        blank_lines_between = "Primeiro parágrafo.\n\nSegundo.\n\nTerceiro.\n\nQuarto."
        assert _save(owner, workspace, "offer", {"offer_summary": blank_lines_between}).status_code == 204

    def test_a_text_kept_from_before_a_limit_does_not_block_another_field(self, workspace):
        profile = services.profile_for(workspace)
        profile.image_style_notes = "\n".join(f"Linha {number}" for number in range(10))
        profile.save()

        suggestion = suggestions.propose(profile, "image_style", {"image_style": ["Moderno"]})
        assert suggestion.values == {"image_style": ["Moderno"]}

    def test_an_agents_suggestion_past_a_limit_is_refused_with_the_limit(self, workspace):
        profile = services.profile_for(workspace)
        with pytest.raises(services.ProfileError, match="8"):
            suggestions.propose(profile, "image_style", {"image_style": [f"Estilo {n}" for n in range(9)]})
        with pytest.raises(services.ProfileError, match="concept"):
            suggestions.propose(profile, "mascot", {"concept": "\n".join(["Linha"] * 31)})

    def test_agents_read_each_fields_limits(self):
        reference = suggestions.sections_reference()
        assert "offer_summary [up to 4 lines, 500 characters]" in reference
        assert "themes [list: up to 15 items of up to 120 characters]" in reference
