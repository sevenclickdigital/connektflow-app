"""Rules that answer the reviews of a Google Business Profile.

The send is mocked at ``inbox.services.send_reply``, as in ``test_actions``.
What matters here is which review fires which rule: a rule answers in public
and Google keeps one reply per review, so a rule that fires on a review a
person already answered would overwrite that answer.
"""

import json
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.automations import actions, services
from apps.automations.models import AutomationLog, AutomationRule
from apps.inbox.models import InboxMessage
from apps.members.models import WorkspaceMembership
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace


@pytest.fixture
def workspace(db, organization):
    return Workspace.objects.create(name="Reviews WS", organization=organization)


@pytest.fixture
def profile(db, workspace):
    return SocialAccount.objects.create(
        workspace=workspace,
        platform="google_business",
        account_platform_id="locations/11",
        account_name="Glass Shop",
        oauth_access_token="tok",
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )


def make_rule(profile, **fields):
    defaults = {
        "workspace": profile.workspace,
        "social_account": profile,
        "name": "Thank reviewers",
        "trigger_type": AutomationRule.TriggerType.REVIEW,
        "is_active": True,
        "public_reply_enabled": True,
        "public_reply_texts": ["Thank you, {sender_name}!"],
        "once_per_sender_per_post": False,
    }
    return AutomationRule.objects.create(**{**defaults, **fields})


def make_review(profile, *, stars=5, platform_id="accounts/1/locations/11/reviews/r1", **extra):
    return InboxMessage.objects.create(
        workspace=profile.workspace,
        social_account=profile,
        platform_message_id=platform_id,
        message_type=InboxMessage.MessageType.REVIEW,
        sender_name="Dana",
        body="Great service",
        extra={"star_rating": stars, **extra},
        received_at=timezone.now(),
    )


def _run(message):
    with patch("apps.inbox.services.send_reply") as send:
        actions.run_for_message(str(message.id))
    return send


def test_a_review_is_answered_in_public_with_the_reviewers_name(profile):
    rule = make_rule(profile)
    review = make_review(profile)

    send = _run(review)

    assert send.call_count == 1
    assert send.call_args.kwargs["body"] == "Thank you, Dana!"
    log = AutomationLog.objects.get(inbox_message=review)
    assert log.rule_id == rule.id
    assert log.outcome == AutomationLog.Outcome.SENT


def test_only_the_listed_stars_fire_the_rule(profile):
    make_rule(profile, review_ratings=[4, 5])

    assert _run(make_review(profile, stars=2, platform_id="r-low")).call_count == 0
    assert _run(make_review(profile, stars=4, platform_id="r-high")).call_count == 1


def test_a_review_already_answered_is_left_alone(profile):
    """Google keeps one reply per review: answering again would replace what a person wrote."""
    make_rule(profile)
    review = make_review(profile, review_reply="We are sorry, call us.")

    assert _run(review).call_count == 0
    assert not AutomationLog.objects.filter(inbox_message=review).exists()


def test_the_same_review_is_answered_once(profile):
    make_rule(profile)
    review = make_review(profile)

    assert _run(review).call_count == 1
    assert _run(review).call_count == 0


def test_two_reviews_of_the_profile_are_both_answered(profile):
    """A review has no post, so one answered review must not lock the next."""
    make_rule(profile)

    assert _run(make_review(profile, platform_id="r-1")).call_count == 1
    assert _run(make_review(profile, platform_id="r-2")).call_count == 1


def test_a_comment_rule_for_every_account_does_not_take_a_review(profile):
    AutomationRule.objects.create(
        workspace=profile.workspace,
        name="Every comment",
        is_active=True,
        public_reply_enabled=True,
        public_reply_texts=["Thanks for the comment"],
    )

    assert _run(make_review(profile)).call_count == 0


def test_a_review_rule_does_not_take_a_comment(profile):
    make_rule(profile, social_account=None)
    instagram = SocialAccount.objects.create(
        workspace=profile.workspace, platform="instagram", account_platform_id="ig-1", account_name="IG"
    )
    comment = InboxMessage.objects.create(
        workspace=profile.workspace,
        social_account=instagram,
        platform_message_id="c-1",
        message_type=InboxMessage.MessageType.COMMENT,
        sender_name="Dana",
        sender_handle="99",
        body="hello",
        extra={"from": {"id": "99"}},
        received_at=timezone.now(),
    )

    assert _run(comment).call_count == 0


def test_a_new_review_is_handed_to_the_automations(profile):
    review = make_review(profile)

    with patch("apps.automations.tasks.run_automation_for_message") as task:
        services.on_inbox_message_created(review)

    task.assert_called_once_with(str(review.id))


# --- The canvas ---------------------------------------------------------------


@pytest.fixture
def owner_client(client, user, workspace, org_owner):
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )
    client.force_login(user)
    return client


def _create_url(workspace, account):
    return reverse("automations:review_create", kwargs={"workspace_id": workspace.id, "account_id": account.id})


def _save_url(workspace, account):
    return reverse("automations:review_flow_save", kwargs={"workspace_id": workspace.id, "account_id": account.id})


def _graph(*replies, ratings=()):
    nodes = [{"id": "trigger", "type": "trigger_review", "x": 80, "y": 160, "data": {"ratings": list(ratings)}}]
    nodes += [
        {"id": f"reply-{index}", "type": "reply_comment", "x": 440, "y": 160 * index, "data": {"text": text}}
        for index, text in enumerate(replies)
    ]
    return json.dumps({"nodes": nodes, "edges": []})


def test_a_new_review_flow_opens_on_the_canvas_without_writing(owner_client, workspace, profile):
    response = owner_client.get(_create_url(workspace, profile))

    assert response.status_code == 200
    assert "automations/flow_builder.html" in [t.name for t in response.templates]
    assert [node["type"] for node in response.context["graph"]["nodes"]] == ["trigger_review", "reply_comment"]
    assert not AutomationRule.objects.filter(workspace=workspace).exists()


def test_saving_the_canvas_creates_the_review_rule_of_the_profile(owner_client, workspace, profile):
    response = owner_client.post(
        _save_url(workspace, profile),
        {
            "graph": _graph("Thank you, {sender_name}!", "We appreciate it, {sender_name}.", ratings=[5, 4]),
            "activate": "1",
            "name": "Thank reviewers",
            "max_per_hour": "12",
        },
    )

    assert response.status_code == 200
    rule = AutomationRule.objects.get(workspace=workspace)
    assert response.json()["rule_id"] == str(rule.id)
    assert response.json()["status"] == "active"
    assert rule.trigger_type == AutomationRule.TriggerType.REVIEW
    assert rule.social_account_id == profile.id
    assert rule.name == "Thank reviewers"
    assert rule.max_per_hour == 12
    assert rule.review_ratings == [4, 5]
    assert rule.public_reply_texts == ["Thank you, {sender_name}!", "We appreciate it, {sender_name}."]
    assert rule.public_reply_mode == AutomationRule.ReplyMode.RANDOM
    assert rule.is_active
    assert not rule.private_reply_enabled
    assert not rule.once_per_sender_per_post
    assert [node["type"] for node in rule.graph["nodes"]] == ["trigger_review", "reply_comment", "reply_comment"]


def test_a_second_save_updates_the_same_rule(owner_client, workspace, profile):
    first = owner_client.post(_save_url(workspace, profile), {"graph": _graph("Thanks!"), "activate": "1"})
    owner_client.post(
        _save_url(workspace, profile),
        {"graph": _graph("Thank you so much!", ratings=[5]), "activate": "1", "rule_id": first.json()["rule_id"]},
    )

    rule = AutomationRule.objects.get(workspace=workspace)
    assert rule.public_reply_texts == ["Thank you so much!"]
    assert rule.review_ratings == [5]


def test_a_flow_cannot_be_turned_on_without_a_reply(owner_client, workspace, profile):
    response = owner_client.post(_save_url(workspace, profile), {"graph": _graph(""), "activate": "1"})

    assert response.status_code == 400
    assert not AutomationRule.objects.filter(workspace=workspace).exists()


def test_a_message_step_drawn_on_a_review_flow_sends_nothing_in_private(owner_client, workspace, profile):
    graph = json.loads(_graph("Thanks!"))
    graph["nodes"].append({"id": "dm", "type": "send_dm", "x": 800, "y": 160, "data": {"text": "Hello in private"}})

    owner_client.post(_save_url(workspace, profile), {"graph": json.dumps(graph), "activate": "1"})

    rule = AutomationRule.objects.get(workspace=workspace)
    assert not rule.private_reply_enabled
    assert rule.private_reply_texts == []


def test_a_profile_of_another_workspace_is_a_404(owner_client, workspace, organization):
    other = Workspace.objects.create(name="Other", organization=organization)
    theirs = SocialAccount.objects.create(
        workspace=other, platform="google_business", account_platform_id="locations/99", account_name="Theirs"
    )

    assert owner_client.get(_create_url(workspace, theirs)).status_code == 404
    assert owner_client.post(_save_url(workspace, theirs), {"graph": _graph("Thanks!")}).status_code == 404


def test_a_rule_of_another_workspace_cannot_be_saved_over(owner_client, workspace, profile, organization):
    other = Workspace.objects.create(name="Other", organization=organization)
    theirs = SocialAccount.objects.create(
        workspace=other, platform="google_business", account_platform_id="locations/99", account_name="Theirs"
    )
    their_rule = make_rule(theirs)

    response = owner_client.post(
        _save_url(workspace, profile), {"graph": _graph("Mine now"), "rule_id": str(their_rule.id)}
    )

    assert response.status_code == 404
    their_rule.refresh_from_db()
    assert their_rule.public_reply_texts == ["Thank you, {sender_name}!"]
    for name in ("review_flow", "review_flow_toggle"):
        url = reverse(f"automations:{name}", kwargs={"workspace_id": workspace.id, "rule_id": their_rule.id})
        assert (owner_client.get(url) if name == "review_flow" else owner_client.post(url)).status_code == 404


def test_an_account_without_reviews_is_a_404(owner_client, workspace):
    instagram = SocialAccount.objects.create(
        workspace=workspace, platform="instagram", account_platform_id="ig-1", account_name="IG"
    )

    assert owner_client.get(_create_url(workspace, instagram)).status_code == 404


def test_editing_a_review_rule_opens_its_canvas(owner_client, workspace, profile):
    rule = make_rule(profile, is_active=False)
    flow_url = reverse("automations:review_flow", kwargs={"workspace_id": workspace.id, "rule_id": rule.id})

    response = owner_client.get(reverse("automations:edit", kwargs={"workspace_id": workspace.id, "rule_id": rule.id}))

    assert response.status_code == 302
    assert response["Location"] == flow_url
    assert owner_client.get(flow_url).context["review_mode"] is True


def test_the_toggle_pauses_and_resumes_a_review_flow(owner_client, workspace, profile):
    rule = make_rule(profile)
    url = reverse("automations:review_flow_toggle", kwargs={"workspace_id": workspace.id, "rule_id": rule.id})

    assert owner_client.post(url).json()["status"] == "paused"
    rule.refresh_from_db()
    assert not rule.is_active

    assert owner_client.post(url).json()["status"] == "active"

    empty = make_rule(profile, is_active=False, public_reply_texts=[])
    url = reverse("automations:review_flow_toggle", kwargs={"workspace_id": workspace.id, "rule_id": empty.id})
    assert owner_client.post(url).status_code == 400


def test_a_viewer_cannot_save_a_review_flow(client, user, workspace, profile, org_owner):
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER
    )
    client.force_login(user)

    response = client.post(_save_url(workspace, profile), {"graph": _graph("y"), "activate": "1"})

    assert response.status_code == 403
    assert not AutomationRule.objects.filter(workspace=workspace).exists()


@pytest.mark.django_db(transaction=True)
def test_a_second_save_locks_and_updates_the_rule_outside_a_test_transaction(client, user, organization, org_owner):
    workspace = Workspace.objects.create(name="Reviews WS", organization=organization)
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )
    profile = SocialAccount.objects.create(
        workspace=workspace, platform="google_business", account_platform_id="locations/11", account_name="Glass Shop"
    )
    client.force_login(user)

    first = client.post(_save_url(workspace, profile), {"graph": _graph("Thanks!"), "activate": "1"})
    second = client.post(
        _save_url(workspace, profile), {"graph": _graph("Thank you!"), "rule_id": first.json()["rule_id"]}
    )

    assert second.status_code == 200
    rule = AutomationRule.objects.get(workspace=workspace)
    assert rule.public_reply_texts == ["Thank you!"]
    assert not rule.is_active
