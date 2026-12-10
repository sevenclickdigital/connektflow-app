"""The webhook step: what it sends, where it refuses to send, and what a failure leaves behind.

The address is the author's, so the tests that matter most are the ones about
where a call must not go. The network is mocked at ``httpx.post`` and name
resolution at ``webhooks.is_safe_url``.
"""

from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from apps.automations import actions, webhooks
from apps.automations import flow as flow_compiler
from apps.automations.models import AutomationLog, AutomationRule, FlowRun
from apps.automations.tests.test_message_rules import _provider, account, make_dm, workspace  # noqa: F401
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace

URL = "https://hooks.example.com/catch/abc123"


def _graph(url=URL, note="Asked for the team, {sender_name}"):
    """A message flow: the trigger, a webhook, then one private message."""
    return {
        "nodes": [
            {
                "id": "trigger",
                "type": "trigger_message",
                "x": 0,
                "y": 0,
                "data": {"source": "", "keywords": [], "exclude_keywords": [], "match_mode": "contains"},
            },
            {"id": "hook", "type": "webhook", "x": 0, "y": 200, "data": {"url": url, "note": note}},
            {"id": "dm", "type": "send_dm", "x": 0, "y": 400, "data": {"text": "Someone will answer soon."}},
        ],
        "edges": [{"from": "trigger", "to": "hook"}, {"from": "hook", "to": "dm"}],
    }


def _rule(account, graph=None):  # noqa: F811
    graph = graph or _graph()
    compiled = flow_compiler.compile_graph(graph, public_replies=False)
    return AutomationRule.objects.create(
        workspace=account.workspace,
        social_account=account,
        name="Call the team",
        trigger_type=AutomationRule.TriggerType.MESSAGE,
        is_active=True,
        once_per_sender_per_post=False,
        public_reply_enabled=False,
        private_reply_enabled=compiled.private_reply_enabled,
        private_reply_texts=compiled.private_reply_texts,
        graph=graph,
    )


def _start(message):
    """Run the flow for ``message``. Returns ``(messages sent, webhook calls queued)``."""
    with _provider() as sent, patch("apps.automations.tasks.deliver_flow_webhook") as task:
        actions.run_for_message(str(message.id))
    return sent, task


class _Response:
    def __init__(self, status_code=200):
        self.status_code = status_code


def _deliver(run, message, *, response=None, error=None, safe=True, attempt=1):
    """Make the call of the run's webhook step. Returns ``(accepted, httpx.post mock, retry task mock)``."""
    with (
        patch("apps.automations.webhooks.is_safe_url", return_value=safe),
        patch("apps.automations.webhooks.httpx.post", return_value=response or _Response(), side_effect=error) as post,
        patch("apps.automations.tasks.deliver_flow_webhook") as retry,
    ):
        accepted = webhooks.deliver(str(run.pk), "hook", str(message.pk), attempt)
    return accepted, post, retry


# --- The step in a flow ---------------------------------------------------------


@pytest.mark.django_db
def test_the_step_queues_its_call_and_the_flow_goes_on(account):  # noqa: F811
    _rule(account)
    message = make_dm(account, "I need help")

    sent, task = _start(message)

    run = FlowRun.objects.get()
    task.assert_called_once_with(str(run.pk), "hook", str(message.pk))
    assert [call["text"] for call in sent] == ["Someone will answer soon."]


def test_a_flow_with_a_webhook_and_one_message_is_walked_step_by_step():
    """Otherwise the single message would go out by the two-channel path and the step would never run."""
    graph = _graph()
    post_flow = SimpleNamespace(trigger_type="comment", post_automation=SimpleNamespace(graph=graph))

    assert flow_compiler._is_sequential(flow_compiler._nodes(graph), graph)
    assert actions._runs_as_graph(post_flow)


def test_an_address_that_is_not_https_is_said_when_saving():
    for url in ("", "http://hooks.example.com/x", "ftp://hooks.example.com", "https://user:pw@hooks.example.com/x"):
        assert webhooks.problems({"url": url}) == ["address"], url
        assert len(flow_compiler.compile_graph(_graph(url=url), public_replies=False).warnings) == 1, url
    assert flow_compiler.compile_graph(_graph(), public_replies=False).warnings == []


# --- The call --------------------------------------------------------------------


@pytest.mark.django_db
def test_the_call_carries_the_flow_the_account_the_person_and_the_message(account):  # noqa: F811
    rule = _rule(account)
    message = make_dm(account, "I need help")
    _start(message)

    accepted, post, _retry = _deliver(FlowRun.objects.get(), message)

    assert accepted is True
    assert post.call_args.args == (URL,)
    assert post.call_args.kwargs["follow_redirects"] is False
    body = post.call_args.kwargs["json"]
    assert body["event"] == "automation.webhook"
    assert body["note"] == "Asked for the team, Dana"
    assert body["flow"] == {"id": str(rule.id), "name": "Call the team"}
    assert body["account"] == {"id": str(account.id), "platform": "instagram", "name": "Glass Shop"}
    assert body["contact"] == {"id": "person-1", "name": "Dana"}
    assert body["message"]["text"] == "I need help"
    assert "oauth" not in str(body).lower() and "tok" not in body["account"].values()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.example.com/x",
        "https://user:pw@hooks.example.com/x",
        "file:///etc/passwd",
        "gopher://hooks.example.com",
        "",
    ],
)
def test_an_address_of_the_wrong_shape_is_never_called(account, url):  # noqa: F811
    _rule(account, _graph(url=url))
    message = make_dm(account)
    _start(message)

    accepted, post, retry = _deliver(FlowRun.objects.get(), message)

    assert accepted is False
    post.assert_not_called()
    retry.assert_not_called()
    assert "Webhook not delivered" in AutomationLog.objects.get().detail


@pytest.mark.django_db
def test_an_address_that_leads_inside_the_network_is_never_called(account):  # noqa: F811
    _rule(account)
    message = make_dm(account)
    _start(message)

    accepted, post, _retry = _deliver(FlowRun.objects.get(), message, safe=False, attempt=webhooks.ATTEMPTS)

    assert accepted is False
    post.assert_not_called()
    assert "not a public https address" in AutomationLog.objects.get().detail


def test_a_name_that_resolves_to_a_private_address_is_refused():
    """The real check, with only the name resolution replaced."""
    private = [(2, 1, 6, "", ("10.0.0.5", 443))]
    with (
        patch("apps.common.validators.socket.getaddrinfo", return_value=private),
        patch("apps.automations.webhooks.httpx.post") as post,
    ):
        assert webhooks._post(URL, {}) == "the address is not a public https address"
    post.assert_not_called()


@pytest.mark.django_db
def test_a_redirect_is_a_failure_and_is_not_followed(account):  # noqa: F811
    _rule(account)
    message = make_dm(account)
    _start(message)

    accepted, post, retry = _deliver(FlowRun.objects.get(), message, response=_Response(302))

    assert accepted is False
    assert post.call_count == 1
    retry.assert_called_once()


@pytest.mark.django_db
def test_a_failed_call_is_tried_again_and_then_written_in_the_history(account):  # noqa: F811
    _rule(account)
    message = make_dm(account)
    _start(message)
    run = FlowRun.objects.get()

    accepted, _post, retry = _deliver(run, message, response=_Response(500))
    assert accepted is False
    retry.assert_called_once_with(str(run.pk), "hook", str(message.pk), 2, schedule=webhooks.RETRY_SECONDS)
    assert "Webhook" not in AutomationLog.objects.get().detail

    accepted, _post, retry = _deliver(run, message, error=httpx.ConnectTimeout("slow"), attempt=webhooks.ATTEMPTS)
    assert accepted is False
    retry.assert_not_called()
    detail = AutomationLog.objects.get().detail
    assert "Webhook not delivered: no answer" in detail
    assert URL not in detail and "abc123" not in detail


@pytest.mark.django_db
def test_a_message_of_another_account_is_not_sent_along(account, organization):  # noqa: F811
    _rule(account)
    message = make_dm(account)
    _start(message)
    other_workspace = Workspace.objects.create(name="Other", organization=organization)
    other_account = SocialAccount.objects.create(
        workspace=other_workspace, platform="instagram", account_platform_id="ig-2", account_name="Other"
    )
    foreign = make_dm(other_account, "private to someone else", platform_id="mid-9")

    _accepted, post, _retry = _deliver(FlowRun.objects.get(), foreign)

    assert post.call_args.kwargs["json"]["message"] is None


@pytest.mark.django_db
def test_a_step_removed_from_the_flow_calls_nothing(account):  # noqa: F811
    rule = _rule(account)
    message = make_dm(account)
    _start(message)
    rule.graph = {"nodes": [node for node in rule.graph["nodes"] if node["id"] != "hook"], "edges": []}
    rule.save(update_fields=["graph"])

    accepted, post, _retry = _deliver(FlowRun.objects.get(), message)

    assert accepted is False
    post.assert_not_called()


# --- Advanced: headers and a body of the author's own ----------------------------


def _advanced(**data):
    graph = _graph()
    graph["nodes"][1]["data"].update(data)
    return graph


@pytest.mark.django_db
def test_written_headers_are_sent_and_the_ones_of_the_request_itself_are_not(account):  # noqa: F811
    headers = [
        {"name": "Authorization", "value": "Bearer secret-key"},
        {"name": "X-Team", "value": "sales"},
        {"name": "Host", "value": "internal.example"},
        {"name": "Content-Length", "value": "1"},
        {"name": "X-Split", "value": "a\r\nX-Injected: yes"},
        {"name": "Bad Name", "value": "x"},
        {"name": "", "value": "ignored"},
    ]
    _rule(account, _advanced(headers=headers))
    message = make_dm(account)
    _start(message)

    _accepted, post, _retry = _deliver(FlowRun.objects.get(), message)

    assert post.call_args.kwargs["headers"] == {
        "User-Agent": webhooks.USER_AGENT,
        "Authorization": "Bearer secret-key",
        "X-Team": "sales",
    }
    assert webhooks.clean_headers(headers)[1] == 4
    assert webhooks.clean_headers([{"name": f"X-{i}", "value": "v"} for i in range(15)])[1] == 5


@pytest.mark.django_db
def test_a_written_body_replaces_the_standard_content_with_its_placeholders_filled(account):  # noqa: F811
    body = '{"lead": {"name": "{sender_name}", "said": "{message_text}"}, "tags": ["{platform}", 3], "{note}": true}'
    _rule(account, _advanced(body=body, note="hot"))
    message = make_dm(account, 'I want "the" plan\n{flow_name}')
    _start(message)

    _accepted, post, _retry = _deliver(FlowRun.objects.get(), message)

    assert post.call_args.kwargs["json"] == {
        "lead": {"name": "Dana", "said": 'I want "the" plan\n{flow_name}'},
        "tags": ["instagram", 3],
        "{note}": True,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("body", ["{not json", '"just text"', "42", "x" * (webhooks.MAX_BODY_LENGTH + 1)])
def test_a_body_that_is_not_json_sends_the_standard_content_and_is_said_when_saving(account, body):  # noqa: F811
    graph = _advanced(body=body)
    _rule(account, graph)
    message = make_dm(account)
    _start(message)

    _accepted, post, _retry = _deliver(FlowRun.objects.get(), message)

    assert post.call_args.kwargs["json"]["event"] == "automation.webhook"
    assert webhooks.problems(graph["nodes"][1]["data"]) == ["body"]
    assert len(flow_compiler.compile_graph(graph, public_replies=False).warnings) == 1


def test_a_header_that_cannot_be_sent_is_said_when_saving():
    graph = _advanced(headers=[{"name": "Host", "value": "x"}])
    assert webhooks.problems(graph["nodes"][1]["data"]) == ["headers"]
    assert len(flow_compiler.compile_graph(graph, public_replies=False).warnings) == 1
    clean = _advanced(headers=[{"name": "X-Key", "value": "k"}], body='{"a": "{sender_name}"}')
    assert flow_compiler.compile_graph(clean, public_replies=False).warnings == []
