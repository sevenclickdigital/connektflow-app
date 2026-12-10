"""Tests for GoogleBusinessProvider reviews and profile: what is read, how a reply and a change are sent."""

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from providers.exceptions import MessagingError
from providers.google_business import BUSINESS_INFO_API, POSTS_API, GoogleBusinessProvider

REVIEW = "accounts/1/locations/11/reviews/abc"


def _resp(payload: dict) -> MagicMock:
    return MagicMock(json=MagicMock(return_value=payload))


def _provider():
    return GoogleBusinessProvider({"client_id": "id", "client_secret": "secret", "location_id": "locations/11"})


def _review(name=REVIEW, *, stars="FIVE", updated="2026-12-01T10:00:00.123456789Z", **extra):
    return {
        "name": name,
        "reviewer": {"displayName": "Dana", "profilePhotoUrl": "https://lh3.example/p.jpg"},
        "starRating": stars,
        "comment": "Great service",
        "createTime": "2026-12-01T09:00:00Z",
        "updateTime": updated,
        **extra,
    }


def test_reviews_come_as_review_messages_with_their_stars():
    provider = _provider()
    provider._request = MagicMock(
        side_effect=[_resp({"accounts": [{"name": "accounts/1"}]}), _resp({"reviews": [_review(stars="FOUR")]})]
    )

    (message,) = provider.get_messages("tok")

    assert provider._request.call_args_list[1].args[:2] == ("GET", f"{POSTS_API}/accounts/1/locations/11/reviews")
    assert provider._request.call_args_list[1].kwargs["params"]["orderBy"] == "updateTime desc"
    assert message.platform_message_id == REVIEW
    assert message.message_type == "review"
    assert message.sender_name == "Dana"
    assert message.text == "Great service"
    assert message.timestamp == datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    assert message.extra["star_rating"] == 4
    assert message.extra["sender_handle"] == ""
    assert "review_reply" not in message.extra


def test_a_review_already_answered_carries_the_reply():
    provider = _provider()
    provider._request = MagicMock(
        side_effect=[
            _resp({"accounts": [{"name": "accounts/1"}]}),
            _resp({"reviews": [_review(reviewReply={"comment": "Thank you!"})]}),
        ]
    )

    (message,) = provider.get_messages("tok")

    assert message.extra["review_reply"] == "Thank you!"


def test_the_read_stops_at_the_first_review_older_than_since():
    provider = _provider()
    provider._request = MagicMock(
        side_effect=[
            _resp({"accounts": [{"name": "accounts/1"}]}),
            _resp(
                {
                    "reviews": [
                        _review(f"{REVIEW}1", updated="2026-12-02T10:00:00Z"),
                        _review(f"{REVIEW}2", updated="2026-11-01T10:00:00Z"),
                    ],
                    "nextPageToken": "more",
                }
            ),
        ]
    )

    messages = provider.get_messages("tok", since=datetime(2026, 12, 1, tzinfo=UTC))

    assert [m.platform_message_id for m in messages] == [f"{REVIEW}1"]
    assert provider._request.call_count == 2


def test_the_next_page_is_read_with_its_token():
    provider = _provider()
    provider._request = MagicMock(
        side_effect=[
            _resp({"accounts": [{"name": "accounts/1"}]}),
            _resp({"reviews": [_review(f"{REVIEW}1")], "nextPageToken": "more"}),
            _resp({"reviews": [_review(f"{REVIEW}2")]}),
        ]
    )

    assert len(provider.get_messages("tok")) == 2
    assert provider._request.call_args_list[2].kwargs["params"]["pageToken"] == "more"


def test_a_reply_is_put_on_the_review():
    provider = _provider()
    provider._request = MagicMock(return_value=_resp({"comment": "Thanks, Dana!"}))

    result = provider.reply_to_comment("tok", REVIEW, "Thanks, Dana!")

    provider._request.assert_called_once_with(
        "PUT", f"{POSTS_API}/{REVIEW}/reply", access_token="tok", json={"comment": "Thanks, Dana!"}
    )
    assert result.platform_message_id == f"{REVIEW}/reply"


def test_a_reply_to_something_that_is_not_a_review_is_refused_before_any_request():
    provider = _provider()
    provider._request = MagicMock()

    with pytest.raises(MessagingError):
        provider.reply_to_comment("tok", "locations/11", "Thanks")

    provider._request.assert_not_called()


def test_a_reply_over_googles_byte_limit_is_refused():
    provider = _provider()
    provider._request = MagicMock()

    with pytest.raises(MessagingError):
        provider.reply_to_comment("tok", REVIEW, "á" * 2049)

    provider._request.assert_not_called()


def test_a_profile_change_names_only_the_changed_fields():
    provider = _provider()
    provider._request = MagicMock(return_value=_resp({}))

    provider.update_business_profile(
        "tok",
        {
            "profile.description": "Glassware made to order",
            "phoneNumbers": {"primaryPhone": "+55 43 3333-0000", "additionalPhones": []},
        },
    )

    provider._request.assert_called_once_with(
        "PATCH",
        f"{BUSINESS_INFO_API}/locations/11",
        access_token="tok",
        params={"updateMask": "profile.description,phoneNumbers"},
        json={
            "profile": {"description": "Glassware made to order"},
            "phoneNumbers": {"primaryPhone": "+55 43 3333-0000", "additionalPhones": []},
        },
    )


def test_a_field_this_screen_does_not_edit_is_refused():
    provider = _provider()
    provider._request = MagicMock()

    with pytest.raises(ValueError):
        provider.update_business_profile("tok", {"title": "Another name"})

    provider._request.assert_not_called()


def test_the_reviews_link_is_the_place_s_with_the_maps_link_as_fallback():
    provider = _provider()
    provider._request = MagicMock(
        side_effect=[
            _resp({"metadata": {"placeId": "ChIJ1", "mapsUri": "https://maps.google.com/?cid=1"}}),
            _resp({"metadata": {"mapsUri": "https://maps.google.com/?cid=1"}}),
            _resp({}),
        ]
    )

    links = [provider.get_reviews_url("tok") for _ in range(3)]

    assert provider._request.call_args.kwargs["params"] == {"readMask": "metadata"}
    assert links == ["https://search.google.com/local/reviews?placeid=ChIJ1", "https://maps.google.com/?cid=1", ""]
