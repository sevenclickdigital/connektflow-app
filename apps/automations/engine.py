"""The graph executor: walk a flow's nodes, sending as it goes, parking on taps.

This is what :mod:`apps.automations.actions` is not. That module runs the v1
shape — one public reply, one DM, both fired at once and then done — and it
stays, because that shape has guards and an audit trail built around it and most
flows never leave it.

This module runs the *graph*: it starts at the trigger, follows edges, and sends
one node at a time. The difference that forces a separate module is **time**. A
flow with a button is not one operation with two halves; it is a conversation
that pauses for as long as the person takes to tap, which may be never. So:

* Progress is **persisted** between steps (:class:`~apps.automations.models.FlowRun`),
  because the process that sends step 2 is a different process, minutes or days
  later, woken by a webhook rather than by the comment.
* Execution is **resumable** from a node id, because a postback carries nothing
  else.
* A run **ends** — explicitly, at a node with no outgoing edge or at an ``end``
  step — so a parked run is distinguishable from a finished one.
* A ``delay`` step pauses its branch for a set time: the wait is written on the
  run (``FlowRun.timers``) and a scheduled task continues past it
  (:func:`resume_from_timer`). The other branches go on meanwhile.
* A message leaves by one output per way the person may react to it: the plain
  one runs at once, a button's when it is tapped, and, on a message set to wait
  for an answer, ``replied`` when the person writes back
  (:func:`resume_from_reply`) or ``no_reply`` when the time given runs out.

**The walk is bounded three ways**, and each bound exists because the graph is
author-drawn and nothing validates it as a DAG:

1. ``visited`` — a node already executed in this run is not executed again, so a
   cycle terminates instead of messaging someone forever.
2. :data:`MAX_STEPS_PER_WAKE` — one wake sends at most this many messages, so a
   long chain cannot become a flood that reads as spam and gets the account
   rate-limited.
3. The run is abandoned on the first send failure, rather than continuing. A
   flow whose step 2 failed should not deliver step 3 as though the person had
   seen step 2.

**Nothing here raises.** Every caller is a webhook handler or a queue worker,
and the same reasoning as ``services.on_inbox_message_created`` applies: losing
the customer's message is strictly worse than failing to automate a reply to it.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.automations import flow as flow_compiler
from apps.automations.models import AutomationLog, AutomationRule, FlowRun, LogStep

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_STEPS_PER_WAKE",
    "POSTBACK_PREFIX",
    "parse_postback",
    "resume_from_postback",
    "resume_from_reply",
    "resume_from_timer",
    "start_run",
]

#: Messages one wake may send before parking. See the module docstring.
#:
#: Five is the number of consecutive messages a person can receive without it
#: reading as a flood — the reference flows in this space send two or three.
MAX_STEPS_PER_WAKE = 5

#: The nodes the walk sends, all of them as private messages. ``reply_comment``
#: is absent on purpose: it is the public reply, and ``actions`` posts it under
#: the comment before the walk starts. The walk passes through it like a
#: trigger — sending it here would put the public reply's text in the person's
#: inbox as well.
_DM_NODE_TYPES = frozenset({"send_dm", "send_card", "send_audio"})

#: Marks a postback payload as ours. Meta hands the payload back verbatim, and
#: the same webhook receives payloads from any other integration the Page has
#: ever had, plus Meta's own ``GET_STARTED``. A payload that is not ours must be
#: ignored rather than parsed into a node id that happens to collide.
POSTBACK_PREFIX = "bbflow"


def build_postback(run_id: Any, node_id: str) -> str:
    """The opaque payload a postback button carries.

    ``bbflow:<run>:<node>``. The run id makes the payload single-use in
    practice — a tap on a button from a run that has been superseded resolves to
    a row that is no longer waiting, and is declined — and the node id says
    where to continue. Meta caps the payload at 1000 characters, which two UUIDs
    and a prefix are nowhere near.

    **The payload is not a secret and is not trusted.** It arrives from the
    network and names a row; :func:`resume_from_postback` re-reads that row and
    re-checks that it belongs to the account the webhook was delivered for.
    """
    return f"{POSTBACK_PREFIX}:{run_id}:{node_id}"


def parse_postback(payload: Any) -> tuple[str, str] | None:
    """Split one of our payloads into ``(run_id, node_id)``, or ``None``.

    ``None`` for anything that is not ours — another integration's payload,
    Meta's ``GET_STARTED``, a truncated string. The caller treats that as "this
    postback is not a flow step", which is the common case on a Page that has
    other automations attached.
    """
    if not isinstance(payload, str):
        return None
    parts = payload.split(":", 2)
    if len(parts) != 3 or parts[0] != POSTBACK_PREFIX:
        return None
    run_id, node_id = parts[1].strip(), parts[2].strip()
    if not run_id or not node_id:
        return None
    return run_id, node_id


# ---------------------------------------------------------------------------
# Graph helpers
# ---------------------------------------------------------------------------


def _nodes_by_id(graph: Any) -> dict[str, dict]:
    """Every well-formed node, keyed by id.

    Tolerant for the reason given in ``flow._nodes``: the graph is a JSONField
    written by a browser, so a malformed entry is a front-end bug and the right
    response is to run what is readable rather than refuse the whole flow.
    """
    if not isinstance(graph, dict):
        return {}
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return {}
    return {
        node["id"]: node
        for node in nodes
        if isinstance(node, dict) and isinstance(node.get("id"), str) and isinstance(node.get("type"), str)
    }


#: The outputs of a message that waits for the person's answer.
REPLIED_BRANCH = "replied"
NO_REPLY_BRANCH = "no_reply"


def _next_node_ids(graph: Any, node_id: str, *, branch: str = "", strict: bool = False) -> list[str]:
    """Every node that follows ``node_id``, in drawn order. Empty at the end.

    **A node may have more than one successor, and all of them run.** That is
    what lets one trigger fan out to a public reply *and* a DM — the shape
    authors reach for first, and the one the two-channel path used to express
    by having two reply channels rather than two edges. Returning a single id
    would make the second connection a line the canvas drew and the engine
    silently ignored.

    ``branch`` selects edges by label, which is how a condition picks between
    its two outputs (``"true"`` / ``"false"``) and how a reply button picks the
    edge belonging to the button that was tapped. An unlabelled edge is the
    default: it matches when no branch was asked for, and it is also the
    fallback when a branch *was* asked for and nothing carries that label — so
    a condition whose author only wired one output still goes somewhere
    instead of silently ending the flow.

    ``strict`` drops that fallback. A message's plain output is its "next
    step", which already ran when the message went out: a button or an answer
    with nothing connected to it must end there, not run that step again.
    """
    if not isinstance(graph, dict):
        return []
    edges = graph.get("edges")
    if not isinstance(edges, list):
        return []

    labelled: list[str] = []
    unlabelled: list[str] = []
    for edge in edges:
        if not isinstance(edge, dict) or edge.get("from") != node_id:
            continue
        target = edge.get("to")
        if not isinstance(target, str) or not target:
            continue
        label = edge.get("branch") or ""
        if label:
            if branch and label == branch:
                labelled.append(target)
        else:
            unlabelled.append(target)

    if branch:
        # The labelled edges win outright when any exist; the unlabelled ones
        # are the fallback for an output the author never wired.
        return labelled if strict else labelled or unlabelled
    # No branch asked for: only the default edges. A labelled edge belongs to a
    # specific button or condition outcome and must not fire on its own.
    return unlabelled


def _next_node_id(graph: Any, node_id: str, *, branch: str = "", strict: bool = False) -> str:
    """The first successor of ``node_id``, or ``""``.

    Kept for the callers that genuinely want one node — resuming a postback
    picks a single edge, and ``actions._first_step_id`` names where a run
    begins. The walk itself uses :func:`_next_node_ids`.
    """
    nodes = _next_node_ids(graph, node_id, branch=branch, strict=strict)
    return nodes[0] if nodes else ""


# ---------------------------------------------------------------------------
# Random nodes
# ---------------------------------------------------------------------------

#: How many outputs a ``random`` node may have. Mirrored by the editor.
MAX_RANDOM_BRANCHES = 10


def random_branches(graph: Any, node: dict) -> list[str]:
    """The outputs of a ``random`` node that lead somewhere, by label, in order.

    The node's outputs are labelled ``"0"`` to ``count - 1``. One the author
    left unconnected is not a candidate: picking it would end the flow for a
    share of the people for no reason they could see on the canvas.
    """
    data = node.get("data")
    count = data.get("count") if isinstance(data, dict) else None
    if isinstance(count, bool) or not isinstance(count, int):
        count = 2
    count = max(2, min(MAX_RANDOM_BRANCHES, count))
    edges = graph.get("edges") if isinstance(graph, dict) else None
    wired = {
        str(edge.get("branch"))
        for edge in (edges if isinstance(edges, list) else [])
        if isinstance(edge, dict) and edge.get("from") == node.get("id") and edge.get("branch") and edge.get("to")
    }
    return [label for label in map(str, range(count)) if label in wired]


def random_branch(graph: Any, node: dict, seed: str, row: AutomationLog | None = None) -> str:
    """Which output of a ``random`` node one comment takes; ``""`` when none is connected.

    At random, the output is derived from ``seed`` (the comment's id) and the
    node's id instead of drawn on the spot. The public reply and the private
    walk are worked out separately, and a run resumes after a tap in another
    process: all of them have to land on the same output, or a person would get
    the comment reply of one path and the message of another.

    A node set to take its outputs in order needs ``row``, the comment's claim,
    where the output it was given is kept (:func:`sequence_branch`). Without
    the row, or once its rule is gone, there is nowhere to keep the order and
    the comment gets the derived output instead.
    """
    branches = random_branches(graph, node)
    if not branches:
        return ""
    data = node.get("data")
    in_sequence = isinstance(data, dict) and data.get("mode") == "sequence"
    if in_sequence and row is not None and row.rule_id:
        return sequence_branch(row, str(node.get("id")), branches)
    digest = hashlib.sha256(f"{seed}:{node.get('id')}".encode()).digest()
    return branches[int.from_bytes(digest[:8], "big") % len(branches)]


def sequence_branch(row: AutomationLog, node_id: str, branches: list[str]) -> str:
    """The output a comment takes at a step that goes through its outputs in order.

    The first time a comment reaches the step it is given the output after the
    one the previous comment took (``AutomationRule.sequence_cursors``), back
    to the first after the last; the choice is written on the comment's claim
    (``AutomationLog.paths``) and read from there ever after. A cursor or a
    choice pointing at an output that is no longer connected is ignored.

    The rule's row is locked while the cursor moves, so two comments handled at
    once take two consecutive outputs instead of the same one.
    """
    given = row.paths.get(node_id) if isinstance(row.paths, dict) else None
    if given in branches:
        return given
    rule_id = row.rule_id
    if rule_id is None:
        return branches[0]
    with transaction.atomic():
        rule = AutomationRule.objects.select_for_update().filter(pk=rule_id).only("id", "sequence_cursors").first()
        claim = AutomationLog.objects.select_for_update().filter(pk=row.pk).only("id", "paths").first()
        if rule is None or claim is None:
            return branches[0]
        paths = claim.paths if isinstance(claim.paths, dict) else {}
        given = paths.get(node_id)
        if given not in branches:
            cursors = rule.sequence_cursors if isinstance(rule.sequence_cursors, dict) else {}
            last = cursors.get(node_id)
            given = branches[(branches.index(last) + 1) % len(branches)] if last in branches else branches[0]
            rule.sequence_cursors = {**cursors, node_id: given}
            rule.save(update_fields=["sequence_cursors"])
            claim.paths = {**paths, node_id: given}
            claim.save(update_fields=["paths"])
        row.paths = claim.paths
    return given


def _claim_of(run: FlowRun) -> AutomationLog | None:
    """The claim row of the comment that started this run, where its outputs in order are kept."""
    from apps.automations import guards

    if not run.comment_id:
        return None
    return guards.claimed_comment(run.social_account, run.comment_id)


# ---------------------------------------------------------------------------
# Delay nodes
# ---------------------------------------------------------------------------

#: The longest a ``delay`` step may hold a run. Mirrored by the editor.
#:
#: Under a day on purpose: once the person has tapped a button, Meta accepts a
#: message for 24 hours after their last interaction, and a longer wait would
#: end in a refused send. A private reply to the comment itself has seven days.
MAX_DELAY_SECONDS = 23 * 60 * 60

_DELAY_UNIT_SECONDS = {"seconds": 1, "minutes": 60, "hours": 3600}


def delay_seconds(node: dict, prefix: str = "") -> int:
    """How long a step waits, in seconds, within 1 and :data:`MAX_DELAY_SECONDS`.

    Read from ``amount`` and ``unit`` in the node's data: a ``delay`` step's
    own, or with ``prefix="wait_"`` the time a message gives the person to
    answer. An amount that is missing or unreadable waits one unit; an unknown
    unit counts as seconds, the reading that holds the person up the least.
    """
    data = node.get("data")
    data = data if isinstance(data, dict) else {}
    amount, unit = data.get(f"{prefix}amount"), data.get(f"{prefix}unit")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount != amount:
        amount = 1
    seconds = float(amount) * (_DELAY_UNIT_SECONDS.get(unit, 1) if isinstance(unit, str) else 1)
    return int(max(1, min(MAX_DELAY_SECONDS, seconds)))


def waits_for_reply(node: dict | None) -> bool:
    """Whether this message holds the run until the person writes back, or a set time passes."""
    if not isinstance(node, dict) or node.get("type") not in _DM_NODE_TYPES:
        return False
    data = node.get("data")
    return isinstance(data, dict) and bool(data.get("wait_reply"))


def _drop_timer(run: FlowRun, node_id: str) -> bool:
    """Take a wait off the run. Returns whether it was there.

    Under a lock on the run's row: this is what lets one wake, and only one,
    continue past a wait, and what cancels the time given for an answer once
    the person has answered or tapped.
    """
    with transaction.atomic():
        fresh = FlowRun.objects.select_for_update().only("id", "timers").filter(pk=run.pk).first()
        timers = dict(fresh.timers) if fresh is not None and isinstance(fresh.timers, dict) else {}
        if fresh is None or timers.pop(node_id, None) is None:
            return False
        fresh.timers = timers
        fresh.save(update_fields=["timers", "updated_at"])
    run.timers = timers
    return True


def _park_on_timer(run: FlowRun, node: dict, prefix: str = "") -> None:
    """Hold this branch at a ``delay`` step and schedule the wake that continues it.

    With ``prefix="wait_"`` the node is a message waiting for an answer, and
    the wake is the one that gives up on it.

    The wait is written on the run before the task is scheduled, under a lock
    on the run's row: two branches may reach their waits in the same wake, and
    a wake may be ending another wait at that moment. A wait that could not be
    scheduled ends its branch, like a message that could not be sent.
    """
    from apps.automations.tasks import resume_flow_timer

    node_id = str(node.get("id"))
    due = timezone.now() + timedelta(seconds=delay_seconds(node, prefix))
    try:
        with transaction.atomic():
            fresh = FlowRun.objects.select_for_update().only("id", "timers").get(pk=run.pk)
            timers = dict(fresh.timers) if isinstance(fresh.timers, dict) else {}
            timers[node_id] = due.isoformat()
            fresh.timers = timers
            fresh.save(update_fields=["timers", "updated_at"])
            resume_flow_timer(str(run.pk), node_id, schedule=due)
        run.timers = timers
    except Exception as exc:
        logger.warning("Flow run %s could not wait at node %s error_type=%s", run.pk, node_id, type(exc).__name__)


# ---------------------------------------------------------------------------
# Condition nodes
# ---------------------------------------------------------------------------


#: Condition fields answered by a profile lookup rather than by the comment.
#:
#: ``follows_us`` is the one this exists for: "send the link only to people who
#: follow us", and the loop that asks someone to follow before continuing. The
#: other three arrive in the same response, so offering them costs nothing
#: beyond the branch that reads them.
PROFILE_CONDITION_FIELDS = frozenset({"follows_us", "we_follow_them", "is_verified", "follower_count"})

#: Which Graph field answers each of ours. Named separately so the editor's
#: vocabulary ("follows_us") does not have to match Meta's, and so a renamed
#: Graph field is one line to re-point.
_PROFILE_FIELD_MAP = {
    "follows_us": "is_user_follow_business",
    "we_follow_them": "is_business_follow_user",
    "is_verified": "is_verified_user",
    "follower_count": "follower_count",
}


def _profile_for(context: dict) -> dict:
    """The profile of the person this run is talking to, fetched at most once.

    **Lazy, and cached on the context.** The lookup is a Graph call, and most
    flows never ask a profile question — fetching eagerly would spend a round
    trip per run to answer nothing. Caching matters just as much: a flow with
    three follower checks must not make three calls, and must not be able to
    see a *different* answer at each one.

    ``{}`` is cached too, under a separate flag, so a refusal is not retried
    once per condition. Meta's refusals here are not transient: no consent, a
    blocked business, a platform with no such endpoint.
    """
    if context.get("_profile_loaded"):
        return context.get("_profile") or {}
    context["_profile_loaded"] = True
    context["_profile"] = {}

    run = context.get("run")
    account = getattr(run, "social_account", None)
    recipient = (getattr(run, "recipient_id", "") or "").strip()
    if account is None or not recipient:
        # Before the first tap there is no directly-addressable id, and Meta
        # would refuse anyway: consent comes from the person messaging us.
        return {}

    try:
        from apps.publisher.engine import _resolve_publish_credentials
        from providers import get_provider

        provider = get_provider(account.platform, _resolve_publish_credentials(account))
        profile = provider.fetch_user_profile(account.oauth_access_token, recipient)
    except Exception as exc:
        logger.info(
            "Flow run %s could not read the profile: error_type=%s",
            getattr(run, "pk", None),
            type(exc).__name__,
        )
        return {}

    context["_profile"] = profile if isinstance(profile, dict) else {}
    return context["_profile"]


def _evaluate_profile_condition(field: str, operator: str, value: Any, context: dict) -> bool:
    """Answer a condition about *who* is talking, rather than what they wrote.

    **An unknown answer is always false**, whichever operator was chosen —
    including the negative ones. That is deliberate and worth stating: if Meta
    will not tell us whether someone follows the account, "does not follow"
    must not come out true, because the flow's false branch is where the
    "please follow us" message lives and sending it to an existing follower is
    the one outcome this feature must avoid. A missing answer stops the branch
    instead of guessing at it.
    """
    profile = _profile_for(context)
    graph_field = _PROFILE_FIELD_MAP.get(field, field)
    if graph_field not in profile:
        return False
    actual = profile[graph_field]

    if field == "follower_count":
        try:
            count = int(actual)
            threshold = int(str(value).strip())
        except (TypeError, ValueError):
            return False
        if operator == "greater_than":
            return count > threshold
        if operator == "less_than":
            return count < threshold
        if operator == "equals":
            return count == threshold
        return False

    # The three booleans. ``is_true`` / ``is_false`` rather than a value field,
    # because "follows us: yes" needs no second input and an empty text box
    # next to it would read as something still to fill in.
    truth = bool(actual)
    if operator == "is_false":
        return not truth
    # ``is_true`` and anything unrecognised: the affirmative reading.
    return truth


def evaluate_condition(node: dict, context: dict) -> bool:
    """Whether a condition node takes its ``true`` branch.

    The comparison is deliberately small: one field, one operator, one value.
    A flow author is not writing an expression language, and every operator
    added here is one more thing that can silently mean something other than
    what it looks like.

    ``field`` names something about the person or what they wrote
    (``comment_text``, ``sender_name``); unknown fields read as empty, so a
    typo makes the condition false rather than raising mid-conversation.
    Matching is casefolded because the author typed a word, not a pattern.
    """
    data = node.get("data")
    if not isinstance(data, dict):
        return False

    field = data.get("field") if isinstance(data.get("field"), str) else "comment_text"
    operator = data.get("operator") if isinstance(data.get("operator"), str) else "contains"

    # Profile fields are answered separately: they are booleans and numbers
    # rather than text, and reaching one costs a Graph call that the text
    # fields do not.
    if field in PROFILE_CONDITION_FIELDS:
        return _evaluate_profile_condition(field, operator, data.get("value"), context)

    actual = str(context.get(field, "") or "").casefold()
    expected = data.get("value")
    expected = expected.casefold().strip() if isinstance(expected, str) else ""

    if operator == "contains":
        return bool(expected) and expected in actual
    if operator == "not_contains":
        # True on an empty needle: "does not contain nothing" is vacuously the
        # author's intent to let everything through, and the alternative — a
        # half-filled condition silently blocking every person — is worse.
        return not expected or expected not in actual
    if operator == "equals":
        return actual == expected
    if operator == "is_empty":
        return not actual.strip()
    if operator == "is_not_empty":
        return bool(actual.strip())
    # An unrecognised operator takes the false branch rather than the true one:
    # the false branch is the one that does less.
    return False


# ---------------------------------------------------------------------------
# Sending one node
# ---------------------------------------------------------------------------


def _render(text: Any, context: dict) -> str:
    """Substitute ``{sender_name}`` / ``{account_name}`` in a node's text.

    Same literal-replacement mechanism as ``actions.render_text``, and
    deliberately the same placeholders — a member who learned them in the
    composer must be able to type them into a flow node. Reused via import so
    there is one definition, not two that drift.
    """
    from apps.automations.actions import render_text

    if not isinstance(text, str) or not text:
        return ""
    message = context.get("message")
    if message is None:
        return text
    return render_text(text, message)


def _node_buttons(node: dict, run: FlowRun, context: dict) -> list[dict]:
    """A message node's buttons, with postback payloads bound to this run.

    A ``reply`` button's payload is generated here rather than stored on the
    node, because it has to name *this run* — the same node sends a different
    payload to every person who reaches it. ``build_postback`` points it at the
    button's own node, and the resume picks up from the edge leaving that
    button.
    """
    data = node.get("data")
    if not isinstance(data, dict):
        return []
    raw = data.get("buttons")
    if not isinstance(raw, list):
        return []

    built: list[dict] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        title = _render(entry.get("title"), context)
        if not title.strip():
            continue
        kind = entry.get("type")
        if kind == "url":
            url = entry.get("url")
            if isinstance(url, str) and url.strip():
                built.append({"type": "web_url", "title": title, "url": url.strip()})
        elif kind == "reply":
            # Indexed so two reply buttons on one node resume down different
            # edges — the index is the branch label the edge carries.
            built.append(
                {
                    "type": "postback",
                    "title": title,
                    "payload": build_postback(run.pk, f"{node['id']}#{index}"),
                }
            )
    return built


def _journal(run: FlowRun, context: dict, kind: str, status: str, **fields: Any) -> None:
    """Record one step of this run on the comment's log row (``actions.record_step``).

    The row is looked up once per wake and kept on the context. The record is
    secondary to the flow: a failure here is logged and never stops a send.
    """
    from apps.automations.actions import record_step

    try:
        if "journal_row" not in context:
            context["journal_row"] = context.get("claim") or _claim_of(run)
        record_step(context["journal_row"], kind, status, **fields)
    except Exception as exc:
        logger.warning("Flow run %s could not record a %s step error_type=%s", run.pk, kind, type(exc).__name__)


#: Written on the log when an audio is the first private message to a comment.
AUDIO_FIRST_DETAIL = "An audio cannot be the first private message to a comment; put it after a button the person taps."


def _send_node(node: dict, run: FlowRun, context: dict) -> bool:
    """Deliver one message node. Returns whether it went out.

    Routed straight at the provider rather than through ``inbox.services``, for
    the reason spelled out in ``actions._send_private_half``: that module routes
    on ``message_type`` and would turn a DM into a public comment. The dispatch
    is the same three calls it makes — resolve credentials, get provider,
    ``reply_to_message`` — with buttons riding on ``extra``.

    **Addressing changes after the first message.** The opening message of a run
    is a *private reply* to the comment, because the person has never messaged
    the account and has no PSID/IGSID to address. Every later message in the
    same run addresses the person directly, using the id their tap revealed.
    Sending the second message as another private reply would be refused —
    Meta allows one per comment — so until the person has answered, a further
    message in the same wake is not attempted and its branch ends.
    """
    from apps.publisher.engine import _resolve_publish_credentials
    from providers import get_provider

    account = run.social_account
    data = node.get("data") if isinstance(node.get("data"), dict) else {}
    text = _render(data.get("text"), context)
    buttons = _node_buttons(node, run, context)
    image_url = data.get("image_url") if isinstance(data.get("image_url"), str) else ""
    audio_url = ""
    if node.get("type") == "send_audio":
        # An audio goes alone: the attachment carries neither text nor buttons.
        audio_url = data.get("audio_url") if isinstance(data.get("audio_url"), str) else ""
        text, buttons, image_url = "", [], ""

    if not text and not buttons and not image_url and not audio_url:
        # An empty node is skipped rather than failed: it is a step the author
        # added and has not filled in, and the rest of the flow still works.
        return True

    if audio_url and not run.recipient_id:
        # The private reply to a comment takes text or a card, not an
        # attachment: an audio can only go once the person has answered.
        logger.info("Flow run %s cannot open the conversation with an audio; node %s stops.", run.pk, node["id"])
        if isinstance(context.get("details"), list):
            context["details"].append(AUDIO_FIRST_DETAIL)
        _journal(
            run,
            context,
            LogStep.MESSAGE,
            LogStep.FAILED,
            audio=True,
            error=_(
                "An audio cannot be the first private message to a comment: put it after a button the person taps."
            ),
        )
        return False

    extra: dict[str, Any] = {}
    if buttons:
        extra["buttons"] = buttons
    if image_url:
        extra["image_url"] = image_url
    if audio_url:
        extra["audio_url"] = audio_url

    private_reply = False
    if run.recipient_id:
        extra["sender_id"] = run.recipient_id
    elif run.comment_id:
        if context.get("private_reply_sent"):
            logger.info("Flow run %s already used the comment's one private reply; node %s waits.", run.pk, node["id"])
            _journal(
                run,
                context,
                LogStep.MESSAGE,
                LogStep.SKIPPED,
                text=text,
                error=_("Not sent: a comment takes one private message until the person answers it."),
            )
            return False
        extra["private_reply_to_comment_id"] = run.comment_id
        private_reply = True
    else:
        logger.warning("Flow run %s has nobody to address; stopping.", run.pk)
        return False

    sent_as = {
        "text": text,
        "buttons": [button["title"] for button in buttons],
        "image": bool(image_url),
        "audio": bool(audio_url),
    }
    try:
        provider = get_provider(account.platform, _resolve_publish_credentials(account))
        provider.reply_to_message(
            access_token=account.oauth_access_token,
            message_id=run.comment_id or run.recipient_id,
            text=text,
            extra=extra,
            # Never HUMAN_AGENT — an automated message must not claim a person is
            # answering. Same reasoning as ``actions._dispatch_private_reply``.
            human_agent=False,
        )
    except Exception as exc:
        from apps.inbox.services import reply_failure_reason

        _journal(run, context, LogStep.MESSAGE, LogStep.FAILED, error=reply_failure_reason(exc), **sent_as)
        raise
    _journal(run, context, LogStep.MESSAGE, LogStep.SENT, **sent_as)
    if private_reply:
        context["private_reply_sent"] = True
    return True


# ---------------------------------------------------------------------------
# The walk
# ---------------------------------------------------------------------------


def _holds_the_run(node: dict, run: FlowRun, context: dict) -> bool:
    """Whether the run parks on this message: it has a reply button, or waits for an answer."""
    return waits_for_reply(node) or any(b.get("type") == "postback" for b in _node_buttons(node, run, context))


def _wake_context(run: FlowRun, message: Any = None) -> dict:
    """The context of a wake that comes after the comment: a tap, an answer, a wait that ended.

    ``message`` is what the person just wrote, when that is what woke the run;
    otherwise the conditions and the placeholders read the comment that
    started it. The comment's claim travels along so a comment reply drawn
    after the pause is posted by this wake (:func:`_send_deferred_public_reply`).
    """
    row = _claim_of(run)
    context = _context_for(message or getattr(row, "inbox_message", None), run)
    context.update(claim=row, comment=getattr(row, "inbox_message", None), deferred=True, details=[])
    return context


def _record_wake(run: FlowRun, context: dict, sent: int) -> None:
    """Write what a later wake delivered on the comment's claim, when it still exists."""
    row = context.get("claim")
    if row is not None:
        from apps.automations.actions import record_deferred_outcome

        record_deferred_outcome(row, run, private_sent=bool(sent), details=context["details"])


def _send_deferred_public_reply(node: dict, run: FlowRun, context: dict) -> None:
    """Post a comment reply that sat behind a pause: a wait, a button, an answer.

    The public reply is normally posted by ``actions`` before the walk starts.
    One drawn after a pause is left out there and posted here, by the wake that
    ends the pause, through the same claim: a comment gets one public reply.
    It answers the comment, whatever message woke the run.
    """
    from apps.automations.actions import post_public_reply

    message, row = context.get("comment"), context.get("claim")
    data = node.get("data")
    text = _render(data.get("text") if isinstance(data, dict) else "", context)
    if message is None or row is None or not text.strip():
        return
    if getattr(message, "message_type", "") != "comment":
        # A flow started by a private message has no comment to answer under.
        return
    if post_public_reply(message, run.rule, row, text, context.setdefault("details", [])):
        context["public_sent"] = True


def _queue_webhook(run: FlowRun, node: dict, context: dict) -> None:
    """Queue the call of a webhook step. The flow does not wait for the answer.

    The call is made by a task of its own (``webhooks.deliver``): an address
    that is slow or down must not hold the messages that come after the step.
    """
    from apps.automations.tasks import deliver_flow_webhook

    message = context.get("message")
    deliver_flow_webhook(str(run.pk), node["id"], str(message.pk) if message is not None else "")


def _step_without_message(run: FlowRun, graph: Any, node: dict, context: dict, pending: list[str]) -> bool:
    """Carry out a step that sends no private message. Returns whether ``node`` was one.

    Shared by the two loops below, which differ only in what a message with a
    button does. Each kind queues what follows it, or nothing: an ``end`` step
    closes its branch whatever is connected after it, and a ``delay`` holds its
    branch until its wake.
    """
    node_id, node_type = node["id"], node.get("type")
    if node_type == "condition":
        branch = "true" if evaluate_condition(node, context) else "false"
        pending.extend(_next_node_ids(graph, node_id, branch=branch))
        return True
    if node_type == "random":
        branch = random_branch(graph, node, run.comment_id, _claim_of(run))
        pending.extend(_next_node_ids(graph, node_id, branch=branch))
        return True
    if node_type == "end":
        return True
    if node_type == "delay":
        _park_on_timer(run, node)
        _journal(run, context, LogStep.WAIT, LogStep.WAITING, seconds=delay_seconds(node))
        return True
    if node_type == "webhook":
        _queue_webhook(run, node, context)
        _journal(run, context, LogStep.WEBHOOK, LogStep.QUEUED)
        pending.extend(_next_node_ids(graph, node_id))
        return True
    if node_type == "reply_comment" and context.get("deferred"):
        _send_deferred_public_reply(node, run, context)
        pending.extend(_next_node_ids(graph, node_id))
        return True
    return False


def _drain(
    run: FlowRun,
    graph: Any,
    nodes: dict[str, dict],
    pending: list[str],
    visited: list[str],
    context: dict,
    sent: int,
) -> int:
    """Deliver the branches still queued when the run parked on a button.

    Returns the messages sent in this wake, counting those before the park.

    A flow that fans out — public reply on one branch, a DM with a button on
    the other — parks the moment the button goes out. Without this, whichever
    branch happened to be queued behind it would never be delivered at all:
    the run is waiting, and the resume picks up from the *button's* successor,
    not from a sibling that never ran.

    The parked state is already saved by the caller before this runs, so a
    crash here costs the sibling branch and not the wait. Sends are attempted
    one at a time against the same per-wake ceiling; nothing here can park
    again, because a second button would have nothing to resume it — the run
    holds one ``awaiting_node_id``, and it is already spoken for.
    """
    while pending and sent < MAX_STEPS_PER_WAKE:
        node_id = pending.pop(0)
        if not node_id or node_id in visited:
            continue
        node = nodes.get(node_id)
        if node is None:
            continue
        visited.append(node_id)
        node_type = node.get("type")

        if _step_without_message(run, graph, node, context, pending):
            continue

        if node_type in _DM_NODE_TYPES:
            try:
                delivered = _send_node(node, run, context)
            except Exception as exc:
                logger.warning(
                    "Flow run %s failed to send sibling node %s error_type=%s",
                    run.pk,
                    node_id,
                    type(exc).__name__,
                )
                continue
            if not delivered:
                continue
            sent += 1
            # A second message cannot park: the run already waits on one, and
            # two parked nodes would make the next tap or answer ambiguous.
            # Its buttons and its answer lead nowhere; its next step runs.
            if _holds_the_run(node, run, context):
                logger.info("Flow run %s has a second waiting node %s; only its next step runs.", run.pk, node_id)
            pending.extend(_next_node_ids(graph, node_id))
            continue

        pending.extend(_next_node_ids(graph, node_id))

    run.visited_node_ids = visited
    run.save(update_fields=["visited_node_ids", "updated_at"])
    return sent


def _advance(run: FlowRun, graph: Any, start_node_ids: list[str], context: dict) -> int:
    """Walk from ``start_node_ids`` until the flow waits, ends, or hits a bound.

    Returns how many messages went out in this wake.

    The loop is the whole module. Each turn: look the node up, do what its type
    says, then decide where to go — and the three bounds in the module docstring
    are what guarantee it stops.
    """
    nodes = _nodes_by_id(graph)
    visited = list(run.visited_node_ids or [])
    # A queue, not a cursor: a node may have several successors and all of them
    # run, which is what lets one trigger fan out to a public reply and a DM.
    # Breadth-first so sibling branches interleave in drawn order rather than
    # one branch delivering everything before the other starts — the author
    # drew them side by side and that is the order they read in.
    pending = list(start_node_ids)
    sent = 0

    while pending:
        node_id = pending.pop(0)
        if not node_id or node_id in visited:
            # Already run in this run. Silently skipped rather than logged: two
            # branches converging on one node is a normal drawing, not a cycle,
            # and it reaches here exactly the same way.
            continue
        node = nodes.get(node_id)
        if node is None:
            # The author deleted this node after the run parked on it. Ending is
            # the honest outcome: there is no step to deliver.
            logger.info("Flow run %s points at missing node %s; skipping.", run.pk, node_id)
            continue

        visited.append(node_id)
        node_type = node.get("type")

        if _step_without_message(run, graph, node, context, pending):
            continue

        if node_type in _DM_NODE_TYPES:
            if sent >= MAX_STEPS_PER_WAKE:
                logger.info("Flow run %s hit the per-wake message ceiling; parking.", run.pk)
                break
            try:
                delivered = _send_node(node, run, context)
            except Exception as exc:
                # Type only, never ``str(exc)``: a provider error echoes the
                # request back, which contains author and platform text.
                logger.warning(
                    "Flow run %s failed to send node %s error_type=%s",
                    run.pk,
                    node_id,
                    type(exc).__name__,
                )
                delivered = False
            if not delivered:
                # This branch stops; the others continue. One failed send is a
                # reason not to deliver what came *after* it, not a reason to
                # abandon a sibling branch that has nothing to do with it.
                continue
            sent += 1

            # A message with reply buttons, or one set to wait for an answer,
            # parks the run: those outputs are the person's to take. Its plain
            # output and any sibling branch still queued go on now — they are
            # not waiting on anything.
            if _holds_the_run(node, run, context):
                run.awaiting_node_id = node_id
                run.is_waiting = True
                run.visited_node_ids = visited
                try:
                    with transaction.atomic():
                        run.save(update_fields=["awaiting_node_id", "is_waiting", "visited_node_ids", "updated_at"])
                except IntegrityError:
                    # Only a wake from a wait gets here: the person started
                    # another run meanwhile and that one holds the wait for a
                    # tap. This button's branch ends; the rest still goes out.
                    logger.info("Flow run %s could not wait on node %s: a newer run is waiting.", run.pk, node_id)
                    run.awaiting_node_id = ""
                    run.is_waiting = False
                    pending.extend(_next_node_ids(graph, node_id))
                    continue
                if waits_for_reply(node):
                    _park_on_timer(run, node, "wait_")
                    _journal(run, context, LogStep.WAIT_ANSWER, LogStep.WAITING, seconds=delay_seconds(node, "wait_"))
                pending.extend(_next_node_ids(graph, node_id))
                return _drain(run, graph, nodes, pending, visited, context, sent)

            pending.extend(_next_node_ids(graph, node_id))
            continue

        # Trigger nodes, the public reply (see ``_DM_NODE_TYPES``) and anything
        # unrecognised: pass straight through. An
        # unknown type is a node a newer editor drew and this deploy cannot run;
        # skipping it keeps the rest of the flow working rather than stranding
        # the person at a step that will never execute.
        pending.extend(_next_node_ids(graph, node_id))

    # Fell out of the loop: nothing left to wait for.
    run.awaiting_node_id = ""
    run.is_waiting = False
    run.visited_node_ids = visited
    run.save(update_fields=["awaiting_node_id", "is_waiting", "visited_node_ids", "updated_at"])
    return sent


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def _context_for(message, run=None) -> dict:
    """What a condition may read and a placeholder may substitute.

    ``run`` is carried so a profile condition can reach the account and the
    person's id — see :func:`_profile_for`. The profile itself is not fetched
    here: most flows never ask, and an eager lookup would be a Graph call per
    run spent on nothing.
    """
    return {
        "message": message,
        "run": run,
        "comment_text": getattr(message, "body", "") or "",
        "sender_name": getattr(message, "spoken_sender_name", "") or "",
    }


class FlowNotStartedError(Exception):
    """``start_run`` declined, carrying which of its two reasons applied.

    It refuses for two unrelated causes, and collapsing them into a bare
    ``None`` is what made a real diagnosis hunt for a concurrent run that did
    not exist — the comment had simply arrived with no author, because Meta
    omits ``from`` for people the app cannot see. ``detail`` is the sentence
    shown to the user, so each cause reads as itself.
    """

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__(detail)


NO_SENDER_DETAIL = "The platform did not say who commented, so no reply was sent."
RUN_IN_FLIGHT_DETAIL = "A flow is already running for this person."


def start_run(message, rule: AutomationRule, graph: Any, start_node_id: str) -> tuple[FlowRun, int]:
    """Begin a graph walk for one comment or private message. Returns the run and the messages it sent.

    Raises :class:`FlowNotStartedError` when it declines — its ``detail`` says why,
    and is safe to show the user.

    Called by :mod:`apps.automations.actions` once a rule has won the match and
    its guards have been taken — so the once-per-sender-per-post and hourly
    limits are already spent by the time this runs, and this function adds no
    guards of its own.

    **A new run supersedes the person's previous one.** The partial unique
    index allows exactly one waiting run per person per account, so starting a
    second while the first is parked would raise. Rather than refuse the new
    comment, the old run is closed: the person has acted again, and answering
    their *current* comment matters more than keeping them parked on a button
    they did not tap.
    """
    from apps.automations.guards import _bounded

    sender_id = (getattr(message, "sender_handle", "") or "").strip()
    if not sender_id:
        # Meta omits a comment's ``from`` for anyone the app cannot see, which
        # in development mode is everyone without a role on it. Nothing here is
        # broken: there is no person to address a private reply to.
        logger.info("Flow start skipped: inbox message %s has no sender.", getattr(message, "pk", None))
        raise FlowNotStartedError(NO_SENDER_DETAIL)

    sender_key = _bounded(sender_id)
    account = message.social_account

    try:
        with transaction.atomic():
            # Close the previous run first, in the same transaction that opens
            # this one, so the unique index never sees two waiting rows.
            FlowRun.objects.filter(
                social_account=account,
                sender_key=sender_key,
                is_waiting=True,
            ).update(is_waiting=False, awaiting_node_id="", updated_at=timezone.now())

            run = FlowRun.objects.create(
                workspace=message.workspace,
                social_account=account,
                rule=rule,
                sender_key=sender_key,
                comment_id=message.platform_message_id,
                # For a comment, unknown until the person replies: a private
                # reply addresses the comment, and the thread it opens is what
                # reveals the id. A private message already came from it.
                recipient_id=sender_id if getattr(message, "message_type", "") == "dm" else "",
                awaiting_node_id=start_node_id,
                is_waiting=True,
            )
    except IntegrityError:
        # Lost the race to a concurrent trigger for the same person. The winner
        # is answering them; a second run would interleave with it.
        logger.info("Flow start declined: a run already exists for this sender on account %s", account.pk)
        raise FlowNotStartedError(RUN_IN_FLIGHT_DETAIL) from None

    return run, _advance(run, graph, [start_node_id], _context_for(message, run))


def resume_from_postback(account, sender_id: str, payload: str) -> bool:
    """Continue a parked run after the person tapped a button. Returns whether it ran.

    ``False`` covers every "not ours / nothing to do" case — a payload from
    another integration, a run that has finished, a tap on a superseded run's
    button — and none of those is an error.

    **Three things are re-checked, because the payload came from the network.**
    That the payload is ours (:func:`parse_postback`), that the run it names
    belongs to *this* account (a run id is a UUID, and without this check one
    account's webhook could advance another's run), and that the run is still
    waiting at the node the payload claims. The last is what makes a tap
    single-use: tapping the same button twice resumes nothing the second time.
    """
    parsed = parse_postback(payload)
    if parsed is None:
        return False
    run_id, node_ref = parsed

    # ``node#index`` — the index selects which of the node's buttons was tapped,
    # and so which labelled edge to leave by.
    node_id, _, button_index = node_ref.partition("#")

    run = (
        FlowRun.objects.filter(pk=run_id, social_account=account, is_waiting=True)
        .select_related("social_account", "rule")
        .first()
    )
    if run is None:
        logger.debug("Postback ignored: no waiting run %s on account %s", run_id, account.pk)
        return False
    if run.awaiting_node_id != node_id:
        # A tap on an earlier message's button after the flow has moved on.
        logger.debug("Postback ignored: run %s is parked at %s, not %s", run.pk, run.awaiting_node_id, node_id)
        return False

    graph = flow_compiler.rule_graph(run.rule)
    if not graph:
        logger.info("Flow run %s has no flow to resume; closing.", run.pk)
        run.is_waiting = False
        run.awaiting_node_id = ""
        run.save(update_fields=["is_waiting", "awaiting_node_id", "updated_at"])
        return False

    # The tap is what reveals a directly-addressable id for this person. Stored
    # so every later message in the run goes to them rather than as another
    # private reply, which Meta allows only once per comment.
    if sender_id and run.recipient_id != sender_id:
        run.recipient_id = sender_id
        run.save(update_fields=["recipient_id", "updated_at"])

    # The time given for an answer no longer applies: the person acted.
    _drop_timer(run, node_id)

    next_id = _next_node_id(graph, node_id, branch=button_index, strict=True)
    if not next_id:
        run.is_waiting = False
        run.awaiting_node_id = ""
        run.save(update_fields=["is_waiting", "awaiting_node_id", "updated_at"])
        return False

    # **A tap starts a fresh pass, so the visited set is cleared.**
    #
    # ``visited`` bounds one uninterrupted walk: without it a cycle would
    # message somebody forever in a single wake. A tap is not that — it is a
    # deliberate act, minutes or days later, and it is what makes the "follow
    # us, then tap again" loop possible at all. Keeping the old trail would
    # let that loop run exactly once: the second tap would reach the same
    # check node, find it visited, and stop with nothing sent, which reads as
    # the button having broken.
    #
    # The loop stays bounded because each pass still needs a human tap to
    # begin, and each pass is capped by ``MAX_STEPS_PER_WAKE``.
    run.visited_node_ids = []

    # The parked node is already in ``visited``; the walk continues past it.
    # ``run`` carries the account and the recipient id a profile condition
    # needs. This is the path where such a condition actually works: the tap
    # that got us here is what gave Meta the consent to answer.
    context = _wake_context(run)
    _record_wake(run, context, _advance(run, graph, [next_id], context))
    return True


def resume_from_reply(message: Any) -> bool:
    """Continue a run parked on a message that waits for an answer, now that the person wrote back.

    ``message`` is the private message just filed in the inbox. The run is
    found by who sent it: the id a comment's author has is the one their
    messages come from, and a run that already knows who it talks to matches
    on that too. Nothing happens unless a run of this person is parked on a
    message set to wait for an answer — a message with only buttons keeps
    waiting for the tap.

    The park is given up in one conditional update, so an answer and a tap
    arriving together continue the run once. Like a tap, an answer starts a
    fresh pass: it is a person acting, which is what keeps a loop bounded.
    """
    from django.db.models import Q

    from apps.automations.guards import _bounded

    sender_id = (getattr(message, "sender_handle", "") or "").strip()
    account = getattr(message, "social_account", None)
    if not sender_id or account is None:
        return False
    try:
        run = (
            FlowRun.objects.filter(social_account=account, is_waiting=True)
            .filter(Q(sender_key=_bounded(sender_id)) | Q(recipient_id=sender_id))
            .select_related("social_account", "rule")
            .first()
        )
        graph = flow_compiler.rule_graph(getattr(run, "rule", None))
        if run is None or not graph:
            return False
        node_id = run.awaiting_node_id
        if not waits_for_reply(_nodes_by_id(graph).get(node_id)):
            return False
        claimed = FlowRun.objects.filter(pk=run.pk, is_waiting=True, awaiting_node_id=node_id).update(
            is_waiting=False,
            awaiting_node_id="",
            recipient_id=sender_id,
            visited_node_ids=[],
            updated_at=timezone.now(),
        )
        if not claimed:
            return False
        run.is_waiting, run.awaiting_node_id, run.recipient_id, run.visited_node_ids = False, "", sender_id, []
        _drop_timer(run, node_id)

        context = _wake_context(run, message)
        pending = _next_node_ids(graph, node_id, branch=REPLIED_BRANCH, strict=True)
        _record_wake(run, context, _advance(run, graph, pending, context))
    except Exception:
        logger.exception("Could not continue a flow after an answer on account %s", getattr(account, "pk", None))
        return False
    return True


def resume_from_timer(run_id: str, node_id: str) -> bool:
    """Continue a run whose wait at ``node_id`` is over. Returns whether it ran.

    Called by the task :func:`_park_on_timer` scheduled. The wait is taken off
    the run first, under a lock, and a wake that finds it gone does nothing:
    the worker may deliver the same wake twice, and the messages after the
    wait must go out once. A flow deleted meanwhile has nothing to continue.

    At a ``delay`` step the walk goes on past it. At a message that waited for
    an answer, the run gives up the wait and leaves by the message's
    ``no_reply`` output — unless the person answered or tapped meanwhile, or
    the run moved on, in which case there is nothing to give up.

    The walk picks up the run's trail instead of starting a fresh one, unlike
    a tap: a drawing that loops back into its own wait would otherwise message
    the person at every turn with nobody asking for it.

    A run waiting for a tap elsewhere keeps waiting for it: what follows the
    wait is delivered beside that, and a second message cannot hold the run.
    """
    try:
        run = FlowRun.objects.filter(pk=run_id).select_related("social_account", "rule").first()
        if run is None or not _drop_timer(run, node_id):
            return False

        graph = flow_compiler.rule_graph(run.rule)
        if not graph:
            logger.info("Flow run %s has no flow to continue after its wait.", run.pk)
            return False

        nodes = _nodes_by_id(graph)
        if nodes.get(node_id, {}).get("type") in _DM_NODE_TYPES:
            gave_up = FlowRun.objects.filter(pk=run.pk, is_waiting=True, awaiting_node_id=node_id).update(
                is_waiting=False, awaiting_node_id="", updated_at=timezone.now()
            )
            if not gave_up:
                return False
            run.is_waiting, run.awaiting_node_id = False, ""
            pending = _next_node_ids(graph, node_id, branch=NO_REPLY_BRANCH, strict=True)
        else:
            pending = _next_node_ids(graph, node_id)

        visited = list(run.visited_node_ids or [])
        context = _wake_context(run)
        # The comment's one private reply is spent by the first message of
        # the run, in whichever wake it went out.
        context["private_reply_sent"] = any(nodes.get(seen, {}).get("type") in _DM_NODE_TYPES for seen in visited)
        if run.is_waiting:
            sent = _drain(run, graph, nodes, pending, visited, context, 0)
        else:
            sent = _advance(run, graph, pending, context)
        _record_wake(run, context, sent)
    except Exception:
        logger.exception("Flow run %s could not continue after its wait at %s", run_id, node_id)
        return False
    return True
