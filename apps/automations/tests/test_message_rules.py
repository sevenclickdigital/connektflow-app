"""Rules that answer the private messages an account receives.

The provider is mocked at ``providers.get_provider``, as the graph executor's
tests in ``test_actions`` do. What matters here is which message starts which
flow and which is left alone: an automatic message to someone the team is
already talking to, or a welcome sent again at every line a person writes, is
worse than no automation.
"""

import json
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.automations import actions, engine, services, tasks
from apps.automations import flow as flow_compiler
from apps.automations.models import AutomationLog, AutomationRule, FlowRun
from apps.inbox.models import InboxMessage, InboxReply
from apps.members.models import WorkspaceMembership
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace


@pytest.fixture
def workspace(db, organization):
    return Workspace.objects.create(name="Direct WS", organization=organization)


@pytest.fixture
def account(db, workspace):
    return SocialAccount.objects.create(
        workspace=workspace,
        platform="instagram",
        account_platform_id="ig-1",
        account_name="Glass Shop",
        oauth_access_token="tok",
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )


def _graph(*messages, source="", keywords=(), first_only=False, wait_reply=False):
    """A message flow: the trigger, then one private message after the other."""
    nodes = [
        {
            "id": "trigger",
            "type": "trigger_message",
            "x": 0,
            "y": 0,
            "data": {
                "source": source,
                "keywords": list(keywords),
                "exclude_keywords": [],
                "match_mode": "contains",
                "first_message_only": first_only,
            },
        }
    ]
    edges = []
    previous = "trigger"
    for index, text in enumerate(messages):
        node_id = f"dm-{index}"
        data = {"text": text}
        if wait_reply and index == 0:
            data.update(wait_reply=True, wait_amount=60, wait_unit="minutes")
        nodes.append({"id": node_id, "type": "send_dm", "x": 0, "y": 200 * (index + 1), "data": data})
        edges.append({"from": previous, "to": node_id, **({"branch": "replied"} if wait_reply and index == 1 else {})})
        previous = node_id
    return {"nodes": nodes, "edges": edges}


def make_rule(account, *messages, name="Welcome", **options):
    """A saved, active message rule compiled from its canvas, as the builder leaves it."""
    fields = {key: options.pop(key) for key in ("priority", "once_per_sender_per_post", "is_active") if key in options}
    graph = _graph(*(messages or ("Hi {sender_name}!",)), **options)
    compiled = flow_compiler.compile_graph(graph, public_replies=False)
    return AutomationRule.objects.create(
        workspace=account.workspace,
        social_account=account,
        name=name,
        trigger_type=AutomationRule.TriggerType.MESSAGE,
        is_active=fields.get("is_active", True),
        priority=fields.get("priority", 0),
        once_per_sender_per_post=fields.get("once_per_sender_per_post", False),
        include_keywords=compiled.include_keywords,
        message_source=compiled.message_source,
        first_message_only=compiled.first_message_only,
        public_reply_enabled=False,
        private_reply_enabled=compiled.private_reply_enabled,
        private_reply_texts=compiled.private_reply_texts,
        graph=graph,
    )


def make_dm(account, body="hello", *, platform_id="mid-1", sender="person-1", received_at=None, raw=None, **extra):
    return InboxMessage.objects.create(
        workspace=account.workspace,
        social_account=account,
        platform_message_id=platform_id,
        message_type=InboxMessage.MessageType.DM,
        sender_name="Dana",
        sender_handle=sender,
        body=body,
        extra={"sender_id": sender, "message": raw or {}, "attachments": [], **extra},
        received_at=received_at or timezone.now(),
    )


@contextmanager
def _provider():
    """Stands in for the platform: yields the list of messages the flow sent."""
    sent = []

    class _Provider:
        @staticmethod
        def reply_to_message(**kwargs):
            sent.append(kwargs)

    with (
        patch("apps.publisher.engine._resolve_publish_credentials", return_value={}),
        patch("providers.get_provider", return_value=_Provider()),
    ):
        yield sent


def _run(message):
    with _provider() as sent:
        actions.run_for_message(str(message.id))
    return sent


# --- Which message starts which flow -------------------------------------------


def test_a_message_is_answered_in_private_to_whoever_wrote(account):
    rule = make_rule(account)
    message = make_dm(account)

    sent = _run(message)

    assert [call["text"] for call in sent] == ["Hi Dana!"]
    assert sent[0]["extra"]["sender_id"] == "person-1"
    assert "private_reply_to_comment_id" not in sent[0]["extra"]
    assert sent[0]["human_agent"] is False
    log = AutomationLog.objects.get(inbox_message=message)
    assert (log.rule_id, log.outcome) == (rule.id, AutomationLog.Outcome.SENT)


def test_every_message_of_the_flow_is_delivered(account):
    """The person wrote first, so the single private reply a comment allows is not the limit."""
    make_rule(account, "One", "Two", "Three")

    assert [call["text"] for call in _run(make_dm(account))] == ["One", "Two", "Three"]


def test_keywords_decide_whether_the_flow_starts(account):
    make_rule(account, keywords=["price"])

    assert _run(make_dm(account, "good morning", platform_id="m-1")) == []
    assert len(_run(make_dm(account, "what is the PRICE?", platform_id="m-2"))) == 1


def test_a_rule_for_story_replies_only_takes_story_replies(account):
    make_rule(account, source="story_reply")
    story = {"reply_to": {"story": {"id": "s-1", "url": "https://cdn.example/s.jpg"}}}

    assert _run(make_dm(account, platform_id="m-1")) == []
    assert len(_run(make_dm(account, platform_id="m-2", raw=story))) == 1


@pytest.mark.parametrize(
    ("source", "raw", "attachments"),
    [
        ("story_mention", {}, [{"type": "story_mention", "url": ""}]),
        ("share", {}, [{"type": "ig_reel", "url": ""}]),
        ("ad", {"referral": {"source": "ADS", "type": "OPEN_THREAD", "ad_id": "9"}}, []),
    ],
)
def test_each_kind_of_message_is_told_apart(account, source, raw, attachments):
    make_rule(account, source=source)

    assert _run(make_dm(account, platform_id="plain")) == []
    assert len(_run(make_dm(account, platform_id="kind", sender="person-2", raw=raw, attachments=attachments))) == 1


def test_the_rule_for_one_kind_of_message_goes_before_the_rule_for_every_message(account):
    make_rule(account, "Welcome!", name="Every message")
    make_rule(account, "Thanks for answering our story!", name="Stories", source="story_reply")
    story = {"reply_to": {"story": {"id": "s-1"}}}

    assert [call["text"] for call in _run(make_dm(account, raw=story))] == ["Thanks for answering our story!"]


def test_only_the_first_message_of_a_person_starts_a_welcome(account):
    make_rule(account, first_only=True)
    make_dm(account, platform_id="old", received_at=timezone.now() - timedelta(days=30))

    assert _run(make_dm(account, platform_id="again")) == []
    assert len(_run(make_dm(account, platform_id="new", sender="person-2"))) == 1


def test_a_message_from_the_history_starts_nothing(account):
    """Reading an account's conversations files old messages; none of them is answered."""
    make_rule(account)
    old = make_dm(account, received_at=timezone.now() - timedelta(hours=3))

    assert _run(old) == []
    assert not AutomationLog.objects.filter(inbox_message=old).exists()


def test_the_accounts_own_message_starts_nothing(account):
    make_rule(account)

    assert _run(make_dm(account, sender=account.account_platform_id)) == []


def test_an_inactive_rule_starts_nothing(account):
    make_rule(account, is_active=False)

    assert _run(make_dm(account)) == []


def test_a_comment_rule_does_not_take_a_private_message(account):
    AutomationRule.objects.create(
        workspace=account.workspace,
        name="Every comment",
        is_active=True,
        private_reply_enabled=True,
        private_reply_texts=["Sent you the link"],
    )

    assert _run(make_dm(account)) == []


def test_a_whatsapp_message_starts_nothing(workspace):
    whatsapp = SocialAccount.objects.create(
        workspace=workspace, platform="whatsapp", account_platform_id="wa-1", account_name="WA"
    )
    make_rule(whatsapp)

    assert _run(make_dm(whatsapp)) == []


# --- Staying out of a conversation under way -----------------------------------


def test_a_flow_stays_out_of_a_conversation_the_team_answered(account, user):
    make_rule(account, keywords=["price"])
    earlier = make_dm(account, "hi", platform_id="m-1", received_at=timezone.now() - timedelta(hours=2))
    InboxReply.objects.create(
        inbox_message=earlier,
        author=user,
        body="Hello, how can I help?",
        status=InboxReply.Status.SENT,
        sent_at=timezone.now() - timedelta(hours=1),
    )

    assert _run(make_dm(account, "what is the price?", platform_id="m-2")) == []


def test_an_answer_the_team_gave_days_ago_no_longer_keeps_the_flow_out(account, user):
    make_rule(account)
    earlier = make_dm(account, "hi", platform_id="m-1", received_at=timezone.now() - timedelta(days=3))
    InboxReply.objects.create(
        inbox_message=earlier,
        author=user,
        body="Hello!",
        status=InboxReply.Status.SENT,
        sent_at=timezone.now() - timedelta(days=3),
    )

    assert len(_run(make_dm(account, platform_id="m-2"))) == 1


def test_a_flow_with_no_keyword_does_not_start_again_at_the_next_message(account):
    make_rule(account)

    assert len(_run(make_dm(account, platform_id="m-1"))) == 1
    assert _run(make_dm(account, "and another thing", platform_id="m-2")) == []
    assert len(_run(make_dm(account, platform_id="m-3", sender="person-2"))) == 1


def test_a_flow_with_keywords_answers_every_time_it_is_asked_for(account):
    make_rule(account, keywords=["price"])

    assert len(_run(make_dm(account, "price?", platform_id="m-1"))) == 1
    assert len(_run(make_dm(account, "price again", platform_id="m-2"))) == 1


def test_once_per_person_answers_a_person_a_single_time(account):
    make_rule(account, keywords=["price"], once_per_sender_per_post=True)

    assert len(_run(make_dm(account, "price?", platform_id="m-1"))) == 1
    assert _run(make_dm(account, "price again", platform_id="m-2")) == []
    assert len(_run(make_dm(account, "price?", platform_id="m-3", sender="person-2"))) == 1


def test_the_same_message_delivered_twice_is_answered_once(account):
    make_rule(account, keywords=["price"])
    message = make_dm(account, "price?")

    assert len(_run(message)) == 1
    assert _run(message) == []


def test_the_hourly_ceiling_holds_the_flow(account):
    rule = make_rule(account, keywords=["price"])
    AutomationRule.objects.filter(pk=rule.pk).update(max_per_hour=1)

    assert len(_run(make_dm(account, "price?", platform_id="m-1"))) == 1
    late = make_dm(account, "price?", platform_id="m-2", sender="person-2")
    assert _run(late) == []
    assert AutomationLog.objects.get(inbox_message=late).outcome == AutomationLog.Outcome.SKIPPED_LIMIT


# --- Through the worker's door --------------------------------------------------


def test_a_new_private_message_is_handed_to_the_worker(account):
    with patch("apps.automations.tasks.resume_flow_reply") as task:
        services.on_inbox_message_created(make_dm(account))

    task.assert_called_once()


def test_an_answer_continues_the_waiting_flow_and_starts_no_other(account):
    """The answer a flow waits for belongs to it: the welcome must not greet the person mid-flow."""
    make_rule(account, "What do you need?", "Got it!", name="Ask", keywords=["help"], wait_reply=True)
    make_rule(account, "Welcome!", name="Every message", priority=5)

    with _provider() as sent:
        tasks.resume_flow_reply.now(str(make_dm(account, "help", platform_id="m-1").id))
        tasks.resume_flow_reply.now(str(make_dm(account, "a new door", platform_id="m-2").id))

    assert [call["text"] for call in sent] == ["What do you need?", "Got it!"]
    assert not FlowRun.objects.filter(social_account=account, is_waiting=True).exists()


def test_a_tap_continues_a_flow_that_hangs_on_the_account(account):
    graph = _graph("Pick one")
    graph["nodes"][1]["data"]["buttons"] = [{"type": "reply", "title": "More"}]
    graph["nodes"].append({"id": "more", "type": "send_dm", "x": 0, "y": 400, "data": {"text": "Here is more"}})
    graph["edges"].append({"from": "dm-0", "to": "more", "branch": "0"})
    rule = make_rule(account)
    AutomationRule.objects.filter(pk=rule.pk).update(graph=graph)

    with _provider() as sent:
        actions.run_for_message(str(make_dm(account).id))
        run = FlowRun.objects.get(social_account=account, is_waiting=True)
        assert engine.resume_from_postback(account, "person-1", engine.build_postback(run.pk, "dm-0#0")) is True

    assert [call["text"] for call in sent] == ["Pick one", "Here is more"]


# --- The canvas -----------------------------------------------------------------


@pytest.fixture
def owner_client(client, user, workspace, org_owner):
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )
    client.force_login(user)
    return client


def _url(name, workspace, **kwargs):
    return reverse(f"automations:{name}", kwargs={"workspace_id": workspace.id, **kwargs})


def _save(client, workspace, account, graph, **data):
    return client.post(
        _url("message_flow_save", workspace, account_id=account.id), {"graph": json.dumps(graph), **data}
    )


def test_the_chooser_offers_the_triggers_of_each_channel(owner_client, workspace, account):
    SocialAccount.objects.create(
        workspace=workspace,
        platform="facebook",
        account_platform_id="page-1",
        account_name="Page",
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )

    response = owner_client.get(_url("flow_new", workspace))

    available = {
        entry["platform"]: [trigger["key"] for trigger in entry["triggers"]]
        for entry in response.context["trigger_sets"]
    }
    assert available == {
        "facebook": ["comment", "message"],
        "instagram": ["comment", "message", "story_reply", "story_mention", "share", "ad"],
    }


def test_a_new_message_flow_opens_on_the_canvas_without_writing(owner_client, workspace, account):
    response = owner_client.get(_url("message_create", workspace, account_id=account.id) + "?source=story_reply")

    assert response.status_code == 200
    nodes = response.context["graph"]["nodes"]
    assert [node["type"] for node in nodes] == ["trigger_message", "send_dm"]
    assert nodes[0]["data"]["source"] == "story_reply"
    assert response.context["offer_templates"] is True
    assert not AutomationRule.objects.filter(workspace=workspace).exists()


def test_a_kind_of_message_the_channel_lacks_opens_the_flow_for_every_message(owner_client, workspace):
    page = SocialAccount.objects.create(
        workspace=workspace, platform="facebook", account_platform_id="page-1", account_name="Page"
    )

    response = owner_client.get(_url("message_create", workspace, account_id=page.id) + "?source=story_reply")

    assert response.context["graph"]["nodes"][0]["data"]["source"] == ""
    assert [value for value, _label in response.context["message_sources"]] == [""]


def test_saving_the_canvas_creates_the_message_rule_of_the_account(owner_client, workspace, account):
    response = _save(
        owner_client,
        workspace,
        account,
        _graph("Welcome!", source="story_mention", keywords=["hi"], first_only=True),
        activate="1",
        once_per_sender_per_post="1",
    )

    assert response.status_code == 200, response.content
    rule = AutomationRule.objects.get(workspace=workspace)
    assert response.json()["edit_url"] == _url("message_flow", workspace, rule_id=rule.id)
    assert (rule.trigger_type, rule.social_account_id) == (AutomationRule.TriggerType.MESSAGE, account.id)
    assert (rule.message_source, rule.first_message_only) == ("story_mention", True)
    assert rule.include_keywords == [{"text": "hi", "mode": "contains"}]
    assert (rule.private_reply_enabled, rule.private_reply_texts) == (True, ["Welcome!"])
    assert rule.public_reply_enabled is False
    assert (rule.is_active, rule.once_per_sender_per_post) == (True, True)


def test_a_second_save_updates_the_same_rule(owner_client, workspace, account):
    first = _save(owner_client, workspace, account, _graph("One"))
    second = _save(owner_client, workspace, account, _graph("Two"), rule_id=first.json()["rule_id"])

    assert second.status_code == 200
    assert AutomationRule.objects.get(workspace=workspace).private_reply_texts == ["Two"]


def test_a_flow_cannot_be_turned_on_without_a_message(owner_client, workspace, account):
    response = _save(owner_client, workspace, account, _graph(""), activate="1")

    assert response.status_code == 400
    assert not AutomationRule.objects.filter(workspace=workspace).exists()


def test_a_comment_reply_drawn_on_a_message_flow_does_not_run(owner_client, workspace, account):
    graph = _graph("Welcome!")
    graph["nodes"].append({"id": "reply", "type": "reply_comment", "x": 0, "y": 0, "data": {"text": "Thanks!"}})

    response = _save(owner_client, workspace, account, graph, activate="1")

    rule = AutomationRule.objects.get(workspace=workspace)
    assert (rule.public_reply_enabled, rule.public_reply_texts) == (False, [])
    assert response.json()["warnings"]


def test_a_kind_of_message_the_channel_lacks_is_refused_on_save(owner_client, workspace):
    page = SocialAccount.objects.create(
        workspace=workspace, platform="facebook", account_platform_id="page-1", account_name="Page"
    )

    response = _save(owner_client, workspace, page, _graph("Hi", source="story_reply"))

    assert response.status_code == 400
    assert not AutomationRule.objects.filter(workspace=workspace).exists()


def test_an_account_of_another_workspace_is_a_404(owner_client, workspace, organization):
    other = Workspace.objects.create(name="Other", organization=organization)
    foreign = SocialAccount.objects.create(
        workspace=other, platform="instagram", account_platform_id="ig-9", account_name="Other IG"
    )

    assert owner_client.get(_url("message_create", workspace, account_id=foreign.id)).status_code == 404
    assert _save(owner_client, workspace, foreign, _graph("Hi")).status_code == 404
    assert not AutomationRule.objects.exists()


def test_a_rule_of_another_workspace_cannot_be_saved_over(owner_client, workspace, account, organization):
    other = Workspace.objects.create(name="Other", organization=organization)
    foreign = SocialAccount.objects.create(
        workspace=other, platform="instagram", account_platform_id="ig-9", account_name="Other IG"
    )
    theirs = make_rule(foreign, "Theirs")

    response = _save(owner_client, workspace, account, _graph("Mine"), rule_id=str(theirs.id))

    assert response.status_code == 404
    theirs.refresh_from_db()
    assert theirs.private_reply_texts == ["Theirs"]
    assert owner_client.get(_url("message_flow", workspace, rule_id=theirs.id)).status_code == 404
    assert owner_client.post(_url("message_flow_toggle", workspace, rule_id=theirs.id)).status_code == 404


def test_an_account_with_no_private_messages_is_a_404(owner_client, workspace):
    threads = SocialAccount.objects.create(
        workspace=workspace, platform="threads", account_platform_id="t-1", account_name="Threads"
    )

    assert owner_client.get(_url("message_create", workspace, account_id=threads.id)).status_code == 404


def test_editing_a_message_rule_opens_its_canvas(owner_client, workspace, account):
    rule = make_rule(account)

    response = owner_client.get(_url("edit", workspace, rule_id=rule.id))

    assert response.status_code == 302
    assert response.url == _url("message_flow", workspace, rule_id=rule.id)
    canvas = owner_client.get(response.url)
    assert canvas.context["message_mode"] is True
    assert canvas.context["offer_templates"] is False


def test_the_toggle_pauses_and_resumes_a_message_flow(owner_client, workspace, account):
    rule = make_rule(account)
    url = _url("message_flow_toggle", workspace, rule_id=rule.id)

    assert owner_client.post(url).json()["status"] == "paused"
    assert owner_client.post(url).json()["status"] == "active"
    rule.refresh_from_db()
    assert rule.is_active is True


def test_a_viewer_cannot_save_a_message_flow(client, user, workspace, account, org_owner):
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER
    )
    client.force_login(user)

    response = _save(client, workspace, account, _graph("Hi"), activate="1")

    assert response.status_code == 403
    assert not AutomationRule.objects.filter(workspace=workspace).exists()


def test_a_story_reply_filed_by_the_webhook_is_read_as_one(account):
    """The matcher reads what the webhook stored, so the two must agree on where the story is."""
    from apps.automations.matching import MatchContext
    from apps.inbox.webhooks import _handle_facebook_messaging

    with patch("apps.automations.tasks.resume_flow_reply"):
        _handle_facebook_messaging(
            account,
            {
                "sender": {"id": "person-1"},
                "recipient": {"id": account.account_platform_id},
                "timestamp": int(timezone.now().timestamp() * 1000),
                "message": {"mid": "mid-story", "text": "love it", "reply_to": {"story": {"id": "s-1", "url": "x"}}},
            },
        )

    message = InboxMessage.objects.get(social_account=account, message_type=InboxMessage.MessageType.DM)
    assert MatchContext.from_inbox_message(message).source == "story_reply"
