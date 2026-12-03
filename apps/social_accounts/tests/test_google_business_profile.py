"""The business profile screen of a connected Google Business location."""

from datetime import time
from unittest.mock import MagicMock, patch

import pytest
from django.urls import reverse

from apps.members.models import OrgMembership, WorkspaceMembership
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace
from providers.exceptions import APIError

LOCATION = {
    "name": "locations/11",
    "title": "Glass Shop",
    "storefrontAddress": {"addressLines": ["Rua A, 10"]},
    "phoneNumbers": {"primaryPhone": "(43) 3333-0000"},
    "websiteUri": "https://glass.example/",
    "profile": {"description": "Glassware"},
    "regularHours": {
        "periods": [
            {"openDay": "MONDAY", "openTime": {"hours": 8}, "closeDay": "MONDAY", "closeTime": {"hours": 12}},
            {
                "openDay": "MONDAY",
                "openTime": {"hours": 13, "minutes": 30},
                "closeDay": "MONDAY",
                "closeTime": {"hours": 18},
            },
        ]
    },
}
UNCHANGED = {
    "description": "Glassware",
    "phone": "(43) 3333-0000",
    "website": "https://glass.example/",
    "day0_open1": "08:00",
    "day0_close1": "12:00",
    "day0_open2": "13:30",
    "day0_close2": "18:00",
}


@pytest.fixture(autouse=True)
def _english_responses(settings):
    settings.LANGUAGE_CODE = "en-us"


@pytest.fixture
def workspace(db, organization):
    return Workspace.objects.create(name="GBP WS", organization=organization)


@pytest.fixture
def location(workspace):
    return SocialAccount.objects.create(
        workspace=workspace,
        platform="google_business",
        account_platform_id="locations/11",
        account_name="Glass Shop",
        oauth_access_token="token",
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )


def _member(client, user, organization, workspace, role):
    OrgMembership.objects.get_or_create(user=user, organization=organization, defaults={"org_role": "member"})
    WorkspaceMembership.objects.create(user=user, workspace=workspace, workspace_role=role)
    client.force_login(user)
    return client


@pytest.fixture
def manager(client, user, organization, workspace):
    return _member(client, user, organization, workspace, "manager")


@pytest.fixture
def provider():
    fake = MagicMock()
    fake.get_business_profile.return_value = LOCATION
    with patch("apps.social_accounts.google_business_profile._provider_and_token", return_value=(fake, "token")):
        yield fake


def _url(workspace, account):
    return reverse(
        "social_accounts:google_business_profile", kwargs={"workspace_id": workspace.id, "account_id": account.id}
    )


def _body(client, workspace, account):
    return client.get(_url(workspace, account) + "?partial=body", HTTP_HX_REQUEST="true")


def test_the_page_shows_at_once_and_asks_google_for_nothing(manager, workspace, location, provider):
    response = manager.get(_url(workspace, location))

    assert response.status_code == 200
    assert "partial=body" in response.content.decode()
    provider.get_business_profile.assert_not_called()


def test_the_form_opens_with_what_google_holds(manager, workspace, location, provider):
    response = _body(manager, workspace, location)

    initial = response.context["form"].initial
    assert initial["description"] == "Glassware"
    assert initial["day0_open2"] == time(13, 30)
    assert response.context["form"].edit_hours


def test_saving_sends_only_what_changed(manager, workspace, location, provider):
    response = manager.post(_url(workspace, location), {**UNCHANGED, "description": "Glassware made to order"})

    assert response.status_code == 200
    provider.update_business_profile.assert_called_once_with(
        "token", {"profile.description": "Glassware made to order"}
    )
    assert "showToast" in response["HX-Trigger"]


def test_saving_without_a_change_sends_nothing(manager, workspace, location, provider):
    manager.post(_url(workspace, location), UNCHANGED)

    provider.update_business_profile.assert_not_called()


def test_changed_hours_are_sent_whole(manager, workspace, location, provider):
    manager.post(_url(workspace, location), {**UNCHANGED, "day1_open1": "09:00", "day1_close1": "17:00"})

    (_token, changes), _kwargs = provider.update_business_profile.call_args
    assert list(changes) == ["regularHours"]
    periods = changes["regularHours"]["periods"]
    assert [p["openDay"] for p in periods] == ["MONDAY", "MONDAY", "TUESDAY"]
    assert periods[1]["openTime"] == {"hours": 13, "minutes": 30}


def test_a_closing_time_before_the_opening_is_refused(manager, workspace, location, provider):
    response = manager.post(_url(workspace, location), {**UNCHANGED, "day2_open1": "18:00", "day2_close1": "09:00"})

    assert response.context["form"].errors
    provider.update_business_profile.assert_not_called()


def test_hours_the_form_cannot_hold_are_never_sent(manager, workspace, location, provider):
    """A period past midnight would be lost if the form rewrote the hours."""
    overnight = {"openDay": "FRIDAY", "openTime": {"hours": 20}, "closeDay": "SATURDAY", "closeTime": {"hours": 2}}
    provider.get_business_profile.return_value = {**LOCATION, "regularHours": {"periods": [overnight]}}

    assert not _body(manager, workspace, location).context["form"].edit_hours

    manager.post(_url(workspace, location), {**UNCHANGED, "phone": "(43) 3333-1111", "day0_open1": "10:00"})
    provider.update_business_profile.assert_called_once_with("token", {"phoneNumbers.primaryPhone": "(43) 3333-1111"})


def test_a_refusal_from_google_is_shown_on_the_form(manager, workspace, location, provider):
    provider.update_business_profile.side_effect = APIError(
        "API error 400", platform="google_business", status_code=400
    )

    response = manager.post(_url(workspace, location), {**UNCHANGED, "phone": "123"})

    assert response.context["form"].non_field_errors()
    assert "HX-Trigger" not in response


def test_a_profile_google_does_not_return_shows_the_reason(manager, workspace, location, provider):
    provider.get_business_profile.side_effect = APIError("API error 503", platform="google_business", status_code=503)

    response = _body(manager, workspace, location)

    assert response.context["load_error"]


def test_a_location_of_another_workspace_is_a_404(manager, workspace, organization, provider):
    other = Workspace.objects.create(name="Other", organization=organization)
    theirs = SocialAccount.objects.create(
        workspace=other, platform="google_business", account_platform_id="locations/99", account_name="Theirs"
    )

    assert manager.post(_url(workspace, theirs), UNCHANGED).status_code == 404
    provider.update_business_profile.assert_not_called()


def test_a_member_who_cannot_manage_accounts_is_refused(client, user, organization, workspace, location, provider):
    _member(client, user, organization, workspace, "viewer")

    assert client.post(_url(workspace, location), {**UNCHANGED, "phone": "1"}).status_code == 403
    provider.update_business_profile.assert_not_called()
