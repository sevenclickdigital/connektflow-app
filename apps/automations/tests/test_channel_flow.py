"""The flow that answers the comments on every post of a channel.

It is drawn on the canvas like a post's flow, but hangs on the account: its
drawing is kept on the rule. What matters here is that a channel takes one,
that a rule written on the old form opens as the drawing of what it does, and
that the drawing kept on the rule is the one the comment pipeline plays.
"""

import json
from unittest.mock import patch

import pytest
from django.urls import reverse

from apps.automations import actions
from apps.automations import flow as flow_compiler
from apps.automations.models import AutomationLog, AutomationRule, FlowRun, PostAutomation
from apps.automations.tests.test_actions import make_comment
from apps.composer.models import PlatformPost, Post
from apps.members.models import WorkspaceMembership
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace


@pytest.fixture
def workspace(db, organization):
    return Workspace.objects.create(name="Channel WS", organization=organization)


def _account(workspace, platform="instagram", platform_id="ig-own"):
    return SocialAccount.objects.create(
        workspace=workspace,
        platform=platform,
        account_platform_id=platform_id,
        account_name="Glass Shop",
        oauth_access_token="tok",
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )


@pytest.fixture
def account(db, workspace):
    return _account(workspace)


@pytest.fixture
def owner_client(client, user, workspace, org_owner):
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )
    client.force_login(user)
    return client


def _url(name, workspace, **kwargs):
    return reverse(f"automations:{name}", kwargs={"workspace_id": workspace.id, **kwargs})


def _graph(reply="Thanks!", dm="", keywords=("guide",)):
    nodes = [
        {
            "id": "trigger",
            "type": "trigger_comment",
            "x": 0,
            "y": 0,
            "data": {"keywords": list(keywords), "exclude_keywords": [], "match_mode": "contains"},
        }
    ]
    edges = []
    if reply:
        nodes.append({"id": "reply", "type": "reply_comment", "x": 300, "y": 0, "data": {"text": reply}})
        edges.append({"from": "trigger", "to": "reply"})
    if dm:
        nodes.append({"id": "dm", "type": "send_dm", "x": 300, "y": 200, "data": {"text": dm}})
        edges.append({"from": "trigger", "to": "dm"})
    return {"nodes": nodes, "edges": edges}


def _save(client, workspace, account, graph, **data):
    return client.post(
        _url("channel_flow_save", workspace, account_id=account.id), {"graph": json.dumps(graph), **data}
    )


def _form_rule(account, **fields):
    """A rule for every post as the old form left it: no drawing."""
    defaults = {
        "workspace": account.workspace,
        "social_account": account,
        "name": "Written on the form",
        "public_reply_enabled": True,
        "public_reply_texts": ["Thanks!"],
    }
    return AutomationRule.objects.create(**{**defaults, **fields})


# --- The way in -------------------------------------------------------------------


def test_every_post_on_the_channel_leads_to_the_canvas(owner_client, workspace, account):
    posts = owner_client.get(_url("flow_choose_posts", workspace, account_id=account.id))

    assert _url("channel_create", workspace, account_id=account.id) in posts.content.decode()


def test_the_old_address_of_the_form_goes_to_the_canvas(owner_client, workspace, account):
    response = owner_client.get(_url("create", workspace), {"account": str(account.id), "kind": "blank"})

    assert response.status_code == 302
    assert response["Location"] == _url("channel_create", workspace, account_id=account.id)


def test_the_old_address_with_another_workspaces_account_goes_to_the_chooser(owner_client, workspace, organization):
    foreign = _account(Workspace.objects.create(name="Other", organization=organization), platform_id="ig-2")

    response = owner_client.get(_url("create", workspace), {"account": str(foreign.id)})

    assert response["Location"] == _url("flow_new", workspace)


def test_a_new_channel_flow_opens_on_the_canvas_without_writing(owner_client, workspace, account):
    response = owner_client.get(_url("channel_create", workspace, account_id=account.id))

    assert response.status_code == 200
    assert response.context["channel_mode"] is True
    assert [node["type"] for node in response.context["graph"]["nodes"]] == ["trigger_comment"]
    assert response.context["private_replies"] is True
    assert AutomationRule.objects.count() == 0


def test_a_channel_with_no_private_messages_only_answers_in_public(owner_client, workspace):
    threads = _account(workspace, platform="threads", platform_id="th-1")

    response = owner_client.get(_url("channel_create", workspace, account_id=threads.id))
    assert response.context["private_replies"] is False

    _save(owner_client, workspace, threads, _graph(dm="Here it is"), activate="1")
    rule = AutomationRule.objects.get()
    assert (rule.public_reply_enabled, rule.private_reply_enabled, rule.is_active) == (True, False, True)


# --- Saving -----------------------------------------------------------------------


def test_saving_the_canvas_creates_the_rule_for_every_post(owner_client, workspace, account):
    graph = _graph(dm="Here it is")

    response = _save(owner_client, workspace, account, graph, activate="1", name="Guide")

    assert response.status_code == 200
    rule = AutomationRule.objects.get()
    assert response.json()["edit_url"] == _url("channel_flow", workspace, rule_id=rule.id)
    assert (rule.trigger_type, rule.post_scope, rule.social_account) == ("comment", "all", account)
    assert rule.name == "Guide"
    assert rule.include_keywords == [{"text": "guide", "mode": "contains"}]
    assert (rule.public_reply_texts, rule.private_reply_texts) == (["Thanks!"], ["Here it is"])
    assert rule.is_active is True
    assert rule.graph["nodes"][0]["type"] == "trigger_comment"
    assert not PostAutomation.objects.exists()


def test_a_second_save_updates_the_same_rule(owner_client, workspace, account):
    rule_id = _save(owner_client, workspace, account, _graph()).json()["rule_id"]

    _save(owner_client, workspace, account, _graph(reply="Thank you!"), rule_id=rule_id)

    assert AutomationRule.objects.get().public_reply_texts == ["Thank you!"]


def test_a_channel_takes_a_single_flow_for_every_post(owner_client, workspace, account):
    existing = _form_rule(account)

    response = _save(owner_client, workspace, account, _graph())

    assert response.status_code == 400
    assert AutomationRule.objects.count() == 1
    opened = owner_client.get(_url("channel_create", workspace, account_id=account.id))
    assert opened["Location"] == _url("edit", workspace, rule_id=existing.id)


def test_a_flow_with_nothing_to_send_is_saved_but_not_turned_on(owner_client, workspace, account):
    response = _save(owner_client, workspace, account, _graph(reply=""), activate="1")

    assert response.status_code == 400
    assert not AutomationRule.objects.exists()


def test_the_switch_pauses_and_resumes_the_flow(owner_client, workspace, account):
    rule_id = _save(owner_client, workspace, account, _graph(), activate="1").json()["rule_id"]
    toggle = _url("channel_flow_toggle", workspace, rule_id=rule_id)

    assert owner_client.post(toggle).json()["status"] == "paused"
    assert AutomationRule.objects.get().is_active is False
    assert owner_client.post(toggle).json()["status"] == "active"


# --- Whose flow it is -------------------------------------------------------------


def test_an_account_of_another_workspace_is_a_404(owner_client, workspace, organization):
    foreign = _account(Workspace.objects.create(name="Other", organization=organization), platform_id="ig-2")

    assert owner_client.get(_url("channel_create", workspace, account_id=foreign.id)).status_code == 404
    assert _save(owner_client, workspace, foreign, _graph()).status_code == 404
    assert not AutomationRule.objects.exists()


def test_a_rule_of_another_workspace_cannot_be_opened_or_saved_over(owner_client, workspace, account, organization):
    theirs = _form_rule(_account(Workspace.objects.create(name="Other", organization=organization), platform_id="ig-2"))

    assert owner_client.get(_url("channel_flow", workspace, rule_id=theirs.id)).status_code == 404
    assert owner_client.post(_url("channel_flow_toggle", workspace, rule_id=theirs.id)).status_code == 404
    response = _save(owner_client, workspace, account, _graph(reply="Mine now"), rule_id=str(theirs.id))
    assert response.status_code == 404
    theirs.refresh_from_db()
    assert theirs.public_reply_texts == ["Thanks!"]


def test_a_posts_flow_is_not_a_channel_flow(owner_client, workspace, account, user):
    post = Post.objects.create(workspace=workspace, author=user, caption="Launch")
    platform_post = PlatformPost.objects.create(post=post, social_account=account)
    rule = _form_rule(account, post_scope="specific", post_ids=["media-1"])
    PostAutomation.objects.create(workspace=workspace, rule=rule, platform_post=platform_post, graph=_graph())

    assert owner_client.get(_url("channel_flow", workspace, rule_id=rule.id)).status_code == 404
    assert _save(owner_client, workspace, account, _graph(reply="Changed"), rule_id=str(rule.id)).status_code == 404
    rule.refresh_from_db()
    assert (rule.post_scope, rule.public_reply_texts) == ("specific", ["Thanks!"])


def test_a_member_who_cannot_reply_cannot_save(client, user, workspace, account, org_owner):
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER
    )
    client.force_login(user)

    assert _save(client, workspace, account, _graph()).status_code == 403
    assert not AutomationRule.objects.exists()


# --- A rule written on the form ---------------------------------------------------


def test_editing_a_rule_for_every_post_opens_its_canvas(owner_client, workspace, account):
    rule = _form_rule(account)

    response = owner_client.get(_url("edit", workspace, rule_id=rule.id))

    assert response["Location"] == _url("channel_flow", workspace, rule_id=rule.id)


def test_a_rule_for_every_account_keeps_the_form(owner_client, workspace, account):
    rule = _form_rule(account, social_account=None)

    response = owner_client.get(_url("edit", workspace, rule_id=rule.id))

    assert response.status_code == 200
    assert "automations/form.html" in [template.name for template in response.templates]


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"private_reply_enabled": True, "private_reply_texts": ["Here it is"], "top_level_only": True},
        {"public_reply_mode": "random", "public_reply_texts": ["Thanks!", "Thank you!", "Cheers!"]},
        # A fixed text sends the first one: the others are not part of what the rule does.
        {"public_reply_mode": "static", "public_reply_texts": ["Thanks!", "Never sent"]},
        {
            "public_reply_enabled": False,
            "private_reply_enabled": True,
            "private_reply_mode": "random",
            "private_reply_texts": ["One", "Two"],
        },
        {
            "include_keywords": [{"text": "guide", "mode": "exact"}],
            "exclude_keywords": [{"text": "no", "mode": "exact"}],
        },
    ],
)
def test_a_rule_written_on_the_form_opens_as_the_drawing_of_what_it_does(owner_client, workspace, account, fields):
    rule = _form_rule(account, **fields)

    response = owner_client.get(_url("channel_flow", workspace, rule_id=rule.id))
    compiled = flow_compiler.compile_graph(response.context["graph"])

    sent = lambda enabled, texts, mode: (texts if mode == "random" else texts[:1]) if enabled else []  # noqa: E731
    assert compiled.public_reply_texts == sent(
        rule.public_reply_enabled, rule.public_reply_texts, rule.public_reply_mode
    )
    assert compiled.private_reply_texts == sent(
        rule.private_reply_enabled, rule.private_reply_texts, rule.private_reply_mode
    )
    assert compiled.include_keywords == rule.include_keywords
    assert compiled.exclude_keywords == rule.exclude_keywords
    assert compiled.top_level_only == rule.top_level_only
    # Opening it writes nothing: the rule keeps running as it was until it is saved.
    rule.refresh_from_db()
    assert rule.graph == {}


def test_several_variations_are_drawn_behind_a_random_step(account):
    rule = _form_rule(account, public_reply_mode="random", public_reply_texts=["A", "B", "C"])

    graph = flow_compiler.graph_from_rule(rule)

    picks = [node for node in graph["nodes"] if node["type"] == "random"]
    assert [pick["data"]["count"] for pick in picks] == [3]
    assert sorted(edge["branch"] for edge in graph["edges"] if edge["from"] == picks[0]["id"]) == ["0", "1", "2"]
    # One comment still gets one of them.
    assert len(flow_compiler.public_reply_texts(graph, "comment-1")) == 1


# --- The pipeline -----------------------------------------------------------------


def test_the_drawing_kept_on_the_rule_is_the_one_a_comment_plays(owner_client, workspace, account):
    graph = _graph(reply="Check your DMs", dm="Here it is")
    graph["nodes"][2]["data"]["buttons"] = [{"type": "url", "label": "Open", "url": "https://x.test"}]
    _save(owner_client, workspace, account, graph, activate="1")
    message = make_comment(account)
    sent = []

    class _Provider:
        @staticmethod
        def reply_to_message(**kwargs):
            sent.append(kwargs)

    with (
        patch("apps.inbox.services.send_reply") as public_reply,
        patch("apps.publisher.engine._resolve_publish_credentials", return_value={}),
        patch("providers.get_provider", return_value=_Provider()),
    ):
        actions.run_for_message(str(message.id))

    assert public_reply.call_count == 1
    assert [call["text"] for call in sent] == ["Here it is"]
    # A message with a button is a step of the drawing: only the step-by-step engine sends it.
    assert FlowRun.objects.filter(rule=AutomationRule.objects.get()).exists()
    row = AutomationLog.objects.get(inbox_message=message)
    assert (row.outcome, row.private_reply_sent_at is not None) == (AutomationLog.Outcome.SENT, True)
