"""The profile window of the networks that take a change: Facebook Page, WhatsApp number, YouTube channel."""

from datetime import time
from unittest.mock import MagicMock, patch

import pytest
from django.urls import reverse

from apps.members.models import OrgMembership, WorkspaceMembership
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace
from providers.exceptions import APIError

PAGE = {
    "name": "Glass Shop",
    "single_line_address": "Rua A, 10",
    "about": "Glassware",
    "website": "https://glass.example/",
    "phone": "+554333330000",
    "emails": ["hello@glass.example"],
    "hours": {"mon_1_open": "08:00", "mon_1_close": "12:00", "mon_2_open": "13:30", "mon_2_close": "18:00"},
    "price_range": "$$",
    "temporary_status": "operating_as_usual",
}
PAGE_UNCHANGED = {
    "about": "Glassware",
    "website": "https://glass.example/",
    "phone": "+554333330000",
    "email": "hello@glass.example",
    "price_range": "$$",
    "status": "OPERATING_AS_USUAL",
    "day0_open1": "08:00",
    "day0_close1": "12:00",
    "day0_open2": "13:30",
    "day0_close2": "18:00",
}
WHATSAPP = {
    "about": "Glassware made to order",
    "description": "Laboratory glass",
    "vertical": "RETAIL",
    "address": "Rua A, 10",
    "email": "hello@glass.example",
    "websites": ["https://glass.example/"],
}
WHATSAPP_UNCHANGED = {
    "about": "Glassware made to order",
    "description": "Laboratory glass",
    "vertical": "RETAIL",
    "address": "Rua A, 10",
    "email": "hello@glass.example",
    "website1": "https://glass.example/",
}
BRANDING = {"title": "Glass", "description": "Glass videos", "keywords": "glass lab", "defaultLanguage": "pt"}
CHANNEL_UNCHANGED = {"description": "Glass videos", "keywords": "glass lab", "country": ""}


@pytest.fixture(autouse=True)
def _english_responses(settings):
    settings.LANGUAGE_CODE = "en-us"


@pytest.fixture
def workspace(db, organization):
    return Workspace.objects.create(name="Profiles WS", organization=organization)


@pytest.fixture
def manager(client, user, organization, workspace):
    OrgMembership.objects.get_or_create(user=user, organization=organization, defaults={"org_role": "member"})
    WorkspaceMembership.objects.create(user=user, workspace=workspace, workspace_role="manager")
    client.force_login(user)
    return client


def _account(workspace, platform, platform_id):
    return SocialAccount.objects.create(
        workspace=workspace,
        platform=platform,
        account_platform_id=platform_id,
        account_name="Glass Shop",
        oauth_access_token="token",
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )


@pytest.fixture
def provider():
    fake = MagicMock()
    fake.get_page_details.return_value = PAGE
    fake.get_business_profile.return_value = WHATSAPP
    fake.get_channel_branding.return_value = BRANDING
    with patch("apps.publisher.engine._provider_and_access_token", return_value=(fake, "token")):
        yield fake


def _url(account):
    return reverse(
        "social_accounts:account_profile", kwargs={"workspace_id": account.workspace_id, "account_id": account.id}
    )


def _form(client, account):
    return client.get(_url(account) + "?partial=body", HTTP_HX_REQUEST="true").context["form"]


class TestFacebookPage:
    @pytest.fixture
    def page(self, workspace):
        return _account(workspace, "facebook", "1001")

    def test_the_form_opens_with_what_the_page_holds(self, manager, page, provider):
        form = _form(manager, page)

        provider.get_page_details.assert_called_once_with("token", "1001")
        assert form.initial["email"] == "hello@glass.example"
        assert form.initial["status"] == "OPERATING_AS_USUAL"
        assert form.initial["day0_open2"] == time(13, 30)

    def test_saving_sends_only_what_changed(self, manager, page, provider):
        manager.post(_url(page), PAGE_UNCHANGED)
        provider.update_page_details.assert_not_called()

        manager.post(_url(page), {**PAGE_UNCHANGED, "about": "Glassware made to order", "email": ""})
        provider.update_page_details.assert_called_once_with(
            "token", "1001", {"about": "Glassware made to order", "emails": []}
        )

    def test_changed_hours_go_whole_in_the_graph_apis_keys(self, manager, page, provider):
        manager.post(_url(page), {**PAGE_UNCHANGED, "day6_open1": "09:00", "day6_close1": "13:00"})

        provider.update_page_details.assert_called_once_with(
            "token", "1001", {"hours": {**PAGE["hours"], "sun_1_open": "09:00", "sun_1_close": "13:00"}}
        )

    def test_closing_temporarily_sends_the_status(self, manager, page, provider):
        manager.post(_url(page), {**PAGE_UNCHANGED, "status": "TEMPORARILY_CLOSED"})

        provider.update_page_details.assert_called_once_with(
            "token", "1001", {"temporary_status": "TEMPORARILY_CLOSED"}
        )

    def test_what_the_form_cannot_hold_is_never_sent(self, manager, page, provider):
        """Overnight hours would be lost on a rewrite; a Page without a price range or status is not given one."""
        provider.get_page_details.return_value = {
            "name": "Bar",
            "about": "Glassware",
            "hours": {"fri_1_open": "20:00", "fri_1_close": "02:00"},
            "temporary_status": "no_data",
        }
        form = _form(manager, page)
        assert not form.edit_hours
        assert "price_range" not in form.fields
        assert "status" not in form.fields

        posted = {"about": "Glassware", "price_range": "$", "status": "TEMPORARILY_CLOSED", "day0_open1": "10:00"}
        manager.post(_url(page), posted)
        provider.update_page_details.assert_not_called()

    def test_a_refusal_is_shown_on_the_form_naming_the_network(self, manager, page, provider):
        provider.update_page_details.side_effect = APIError("API error 403", platform="facebook", status_code=403)

        response = manager.post(_url(page), {**PAGE_UNCHANGED, "about": "New"})

        assert "Facebook" in response.context["form"].non_field_errors()[0]
        assert "HX-Trigger" not in response


class TestWhatsAppNumber:
    @pytest.fixture
    def number(self, workspace):
        return _account(workspace, "whatsapp", "2002")

    def test_saving_sends_only_what_changed(self, manager, number, provider):
        manager.post(_url(number), WHATSAPP_UNCHANGED)
        provider.update_business_profile.assert_not_called()

        changed = {**WHATSAPP_UNCHANGED, "vertical": "", "website2": "glass.example/loja"}
        manager.post(_url(number), changed)
        provider.update_business_profile.assert_called_once_with(
            "token", {"vertical": "", "websites": ["https://glass.example/", "https://glass.example/loja"]}
        )

    def test_an_about_cannot_be_emptied(self, manager, number, provider):
        """WhatsApp refuses an empty about, so the form does before it."""
        response = manager.post(_url(number), {**WHATSAPP_UNCHANGED, "about": ""})

        assert "about" in response.context["form"].errors
        provider.update_business_profile.assert_not_called()

    def test_a_profile_without_an_about_can_stay_without(self, manager, number, provider):
        provider.get_business_profile.return_value = {"vertical": "OTHER"}

        manager.post(_url(number), {"vertical": "OTHER", "description": "Laboratory glass"})

        provider.update_business_profile.assert_called_once_with("token", {"description": "Laboratory glass"})


class TestYouTubeChannel:
    @pytest.fixture
    def channel(self, workspace):
        return _account(workspace, "youtube", "UC_1")

    def test_saving_hands_over_what_was_read_with_the_change(self, manager, channel, provider):
        """``channels.update`` replaces the part: the provider needs the rest to send it back."""
        manager.post(_url(channel), CHANNEL_UNCHANGED)
        provider.update_channel_branding.assert_not_called()

        manager.post(_url(channel), {**CHANNEL_UNCHANGED, "country": "br"})
        provider.update_channel_branding.assert_called_once_with("token", "UC_1", BRANDING, {"country": "BR"})

    def test_a_country_is_its_two_letter_code(self, manager, channel, provider):
        response = manager.post(_url(channel), {**CHANNEL_UNCHANGED, "country": "B1"})

        assert "country" in response.context["form"].errors
        provider.update_channel_branding.assert_not_called()


@pytest.mark.parametrize("platform", ["instagram", "pinterest", "threads", "tiktok", "linkedin_personal"])
def test_a_network_that_takes_no_change_has_no_profile_window(manager, workspace, provider, platform):
    account = _account(workspace, platform, "3003")

    assert account.profile_editor is None
    assert manager.get(_url(account)).status_code == 404
    assert manager.post(_url(account), {"about": "x"}).status_code == 404


def test_an_account_of_another_workspace_is_a_404(manager, workspace, organization, provider):
    other = Workspace.objects.create(name="Other", organization=organization)
    theirs = _account(other, "facebook", "9009")

    url = reverse("social_accounts:account_profile", kwargs={"workspace_id": workspace.id, "account_id": theirs.id})

    assert manager.post(url, {**PAGE_UNCHANGED, "about": "Mine now"}).status_code == 404
    provider.update_page_details.assert_not_called()


def test_a_member_who_cannot_manage_accounts_is_refused(client, user, organization, workspace, provider):
    page = _account(workspace, "facebook", "1001")
    OrgMembership.objects.get_or_create(user=user, organization=organization, defaults={"org_role": "member"})
    WorkspaceMembership.objects.create(user=user, workspace=workspace, workspace_role="viewer")
    client.force_login(user)

    assert client.post(_url(page), {**PAGE_UNCHANGED, "about": "x"}).status_code == 403
    provider.update_page_details.assert_not_called()
