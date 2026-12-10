"""The canvas's compiler: a drawn graph in, executable rule fields out.

The flow builder lets an author draw nodes and connect them. The engine
(:mod:`apps.automations.matching`, :mod:`apps.automations.actions`) knows
nothing about nodes — it reads keywords and two reply bodies off an
:class:`~apps.automations.models.AutomationRule`. This module is the only place
those two representations meet.

**The direction is one-way, and deliberately so.** The canvas compiles *down*
into rule fields; the rule is never decompiled back into a canvas. The stored
``PostAutomation.graph`` is what reopens in the editor. Deriving the canvas from
the rule instead would discard node positions and any node the v1 engine cannot
execute, which means reopening a flow would silently redraw it — the one
behaviour that makes an author stop trusting a builder.

**What v1 actually executes.** Three node types compile to something:

* ``trigger_comment`` — the keyword list and the post scope.
* ``trigger_review`` — which star ratings a review flow answers; its
  ``reply_comment`` steps are the public reply to the review.
* ``trigger_message`` — which private messages a message flow answers, by kind
  and by keyword; its ``send_dm`` and ``send_card`` steps answer in private.
* ``reply_comment`` — the public reply under the comment.
* ``send_dm`` — the private reply to the comment.
* ``random`` — sends each comment down one of its outputs (see
  :func:`public_reply_texts` and ``engine.random_branch``).
* ``delay`` — holds its branch for a set time (``engine.resume_from_timer``).
* ``end`` — closes its branch: nothing drawn after it runs.
* ``send_audio`` — a private message that is one audio of the media library.
* ``webhook`` — calls an address outside this system and lets the flow go on
  (:mod:`apps.automations.webhooks`).

That is exactly the set ``AutomationRule`` can express, and the limit is the
*engine's*, not the canvas's: the rule has two reply channels and fires them as
two independent halves, with no per-conversation state to sequence a third step
against. Node types beyond these three are **preserved in the graph and
reported as inert** by :func:`unsupported_nodes` rather than dropped. Dropping
them would delete an author's work on reopen; executing them is not possible
yet; so the honest third option is to keep them, draw them, and have the editor
say plainly that they will not run. When a multi-step engine lands, those nodes
are already drawn and already stored.

**Multiple nodes of an executable type collapse into one channel's text list.**
Two ``reply_comment`` nodes in a row cannot be sequenced — the engine posts one
public reply — so their bodies become two entries in ``public_reply_texts``,
which the rule's ``random`` mode picks between. That is a real reading of "two
replies" rather than a silent loss, and :func:`compile_graph` reports it so the
editor can say so.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from django.utils.translation import gettext as _

__all__ = [
    "EXECUTABLE_NODE_TYPES",
    "CompiledFlow",
    "compile_graph",
    "default_graph",
    "default_message_graph",
    "default_review_graph",
    "graph_from_rule",
    "instantiate_graph",
    "numeric_positions",
    "with_layout",
    "opening_private_messages",
    "public_reply_texts",
    "rule_can_act",
    "rule_graph",
    "unsupported_nodes",
]

#: Node types the engine can carry out.
#:
#: ``send_card`` and ``condition`` joined this set when
#: :mod:`apps.automations.engine` landed; before that the runtime had two reply
#: channels and no way to sequence or branch. They are executed by the graph
#: executor rather than by the two-channel path — see ``actions._runs_as_graph``
#: for which flows take which route.
EXECUTABLE_NODE_TYPES = frozenset(
    {
        "trigger_comment",
        "trigger_review",
        "trigger_message",
        "reply_comment",
        "send_dm",
        "send_card",
        "send_audio",
        "condition",
        "random",
        "delay",
        "end",
        "webhook",
    }
)

#: The entry points. A flow has one, and which one says what it answers.
TRIGGER_NODE_TYPES = frozenset({"trigger_comment", "trigger_review", "trigger_message"})

#: Node types the editor can draw but the engine cannot run yet. Listed rather
#: than inferred so the editor can label each one with why it is inert, and so a
#: typo in a node type is distinguishable from a known-future node.
KNOWN_INERT_NODE_TYPES = frozenset({"add_tag"})

#: Caps mirroring ``apps.automations.forms``. The compiled output goes through
#: that form's cleaners, which enforce these for real; applying them here too
#: means the editor can refuse a twenty-first node instead of showing a
#: validation error from a field the canvas does not render.
MAX_REPLY_NODES = 20


@dataclass
class CompiledFlow:
    """The rule fields a graph compiles to, plus what the author should be told.

    ``warnings`` is not an error channel — a flow that produced warnings still
    compiles and still saves. It carries the two things that are true about the
    drawing but invisible in the result: nodes that will not run, and nodes that
    were merged into one channel.
    """

    include_keywords: list[dict[str, str]] = field(default_factory=list)
    #: Keywords that **veto** a match, checked before the include list — see
    #: ``matching._match_comment``, where exclude deliberately wins.
    exclude_keywords: list[dict[str, str]] = field(default_factory=list)
    public_reply_enabled: bool = False
    public_reply_mode: str = "static"
    public_reply_texts: list[str] = field(default_factory=list)
    private_reply_enabled: bool = False
    private_reply_mode: str = "static"
    private_reply_texts: list[str] = field(default_factory=list)
    top_level_only: bool = False
    #: Star ratings a review flow answers; empty means every rating.
    review_ratings: list[int] = field(default_factory=list)
    #: Which private messages a message flow answers; blank means every one.
    message_source: str = ""
    #: A message flow that only answers a person's first message to the account.
    first_message_only: bool = False
    warnings: list[str] = field(default_factory=list)
    #: Why this flow may be saved but not switched on. Empty when it may run.
    activation_error: str = ""

    @property
    def can_act(self) -> bool:
        """Whether this flow has anything to send.

        The same question ``matching._rule_can_act`` asks of a saved rule, asked
        here of an unsaved graph so the editor can disable "activate" before a
        round trip rather than after one.
        """
        return (self.public_reply_enabled and bool(self.public_reply_texts)) or (
            self.private_reply_enabled and bool(self.private_reply_texts)
        )


def rule_can_act(rule: Any) -> bool:
    """Whether a *saved* rule has an enabled channel holding sendable text.

    The same question :attr:`CompiledFlow.can_act` asks of an unsaved graph, and
    the same one ``matching._rule_can_act`` asks of a candidate. It is restated
    here rather than imported because that one is private to the matcher — the
    convention this codebase already follows in ``views._rule_can_act``, for the
    stated reason: if the two ever disagree the matcher wins, and the only cost
    of the duplication is a flow refused activation that would in fact have run,
    which is the failure direction that stops a send rather than causing one.

    Whitespace is not text, for the reason given in ``matching._has_text``: a
    body of ``"   "`` posts an empty comment or is refused by Meta, so a rule
    holding only that cannot do the thing it won the match to do.
    """

    def has_text(values: Any) -> bool:
        if not isinstance(values, list | tuple):
            return False
        return any(isinstance(value, str) and value.strip() for value in values)

    return (rule.public_reply_enabled and has_text(rule.public_reply_texts)) or (
        rule.private_reply_enabled and has_text(rule.private_reply_texts)
    )


def default_graph(kind: str = "dm") -> dict[str, Any]:
    """The canvas a brand-new flow opens with: a trigger and what ``kind`` asks for.

    Seeded rather than empty because an empty canvas makes the author's first
    decision "which node comes first", which has exactly one correct answer —
    the trigger — and no way to discover it.

    ``kind`` is what the new-rule chooser asked for, and only decides what is
    already drawn — the author can add or delete either reply afterwards:

    * ``"dm"`` — trigger → DM. The default, and the historical shape: the
      public reply is left out because answering publicly to every commenter
      is a choice with an audience-visible cost.
    * ``"comment"`` — trigger → public reply.
    * ``"both"`` — trigger → public reply, and trigger → DM.
    * ``"blank"`` — the trigger alone, for a flow started from a template or
      from nothing.

    Positions are in canvas coordinates and are the editor's to change.
    """
    trigger = {
        "id": "trigger",
        "type": "trigger_comment",
        "x": 80,
        "y": 160,
        "data": {
            "keywords": [],
            "exclude_keywords": [],
            "match_mode": "contains",
            "top_level_only": False,
        },
    }
    dm = {"id": "dm", "type": "send_dm", "x": 440, "y": 160, "data": {"text": ""}}
    reply = {"id": "reply", "type": "reply_comment", "x": 440, "y": 20, "data": {"text": ""}}

    if kind == "blank":
        return {"nodes": [trigger], "edges": []}

    if kind == "comment":
        return {"nodes": [trigger, reply], "edges": [{"from": "trigger", "to": "reply"}]}

    if kind == "both":
        # The DM sits below the public reply, matching the order they happen
        # in: the comment is answered where it was left, then the DM follows.
        dm["y"] = 300
        return {
            "nodes": [trigger, reply, dm],
            "edges": [{"from": "trigger", "to": "reply"}, {"from": "trigger", "to": "dm"}],
        }

    return {"nodes": [trigger, dm], "edges": [{"from": "trigger", "to": "dm"}]}


def default_review_graph() -> dict[str, Any]:
    """The canvas a new review flow opens with: the review trigger and one reply."""
    return {
        "nodes": [
            {"id": "trigger", "type": "trigger_review", "x": 80, "y": 160, "data": {"ratings": []}},
            {"id": "reply", "type": "reply_comment", "x": 440, "y": 160, "data": {"text": ""}},
        ],
        "edges": [{"from": "trigger", "to": "reply"}],
    }


def default_message_graph(source: str = "") -> dict[str, Any]:
    """The canvas a new message flow opens with: the trigger for ``source`` and one private message."""
    return {
        "nodes": [
            {
                "id": "trigger",
                "type": "trigger_message",
                "x": 80,
                "y": 160,
                "data": {
                    "source": source,
                    "keywords": [],
                    "exclude_keywords": [],
                    "match_mode": "contains",
                    "first_message_only": False,
                },
            },
            {"id": "dm", "type": "send_dm", "x": 440, "y": 160, "data": {"text": ""}},
        ],
        "edges": [{"from": "trigger", "to": "dm"}],
    }


def trigger_kind(graph: Any) -> tuple[str, str]:
    """What starts a drawing, as ``(kind, source)``.

    ``kind`` is ``"comment"``, ``"review"`` or ``"message"``, read off the
    first trigger; a drawing without one counts as a comment flow. ``source``
    is the kind of private message a message trigger is limited to, ``""``
    for every message and for the other kinds.
    """
    for node in _nodes(graph):
        if node["type"] == "trigger_message":
            return "message", _message_source(node.get("data"))
        if node["type"] == "trigger_review":
            return "review", ""
        if node["type"] == "trigger_comment":
            break
    return "comment", ""


def with_message_source(graph: dict[str, Any], source: str) -> dict[str, Any]:
    """``graph`` with its message triggers set to answer ``source``. Changes ``graph`` itself."""
    for node in _nodes(graph):
        if node["type"] == "trigger_message":
            node["data"] = {**(node.get("data") or {}), "source": source}
    return graph


def rule_graph(rule: Any) -> dict[str, Any]:
    """The canvas a rule was compiled from: its post's flow, or its own when it hangs on the account. Empty without one."""
    flow = getattr(rule, "post_automation", None)
    graph = getattr(flow, "graph", None) or getattr(rule, "graph", None)
    return graph if isinstance(graph, dict) else {}


def graph_from_rule(rule: Any) -> dict[str, Any]:
    """A drawing that says what a comment rule written outside the canvas does.

    For a rule that has no drawing of its own: the trigger with the rule's
    keywords, then what it answers in public and in private. A channel with
    several texts in "random variation" gets a random step leading to one
    step per text (as many as a random step has outputs), and one with a fixed
    text gets that text alone, so the drawing compiles back into what the rule
    already sends.
    """

    from apps.automations.engine import MAX_RANDOM_BRANCHES

    def words(entries: Any) -> list[str]:
        return [entry["text"] for entry in _keyword_entries({"keywords": entries})]

    # The canvas has one match mode for the whole trigger: the first keyword's.
    modes = [entry["mode"] for entry in _keyword_entries({"keywords": rule.include_keywords})]
    trigger = {
        "id": "trigger",
        "type": "trigger_comment",
        "x": 0,
        "y": 0,
        "data": {
            "keywords": words(rule.include_keywords),
            "exclude_keywords": words(rule.exclude_keywords),
            "match_mode": modes[0] if modes else "contains",
            "top_level_only": bool(rule.top_level_only),
        },
    }
    nodes: list[dict[str, Any]] = [trigger]
    edges: list[dict[str, Any]] = []

    def channel(prefix: str, node_type: str, enabled: bool, texts: Any, mode: str, left: int) -> int:
        """Draw one channel's steps under the trigger, from ``left`` on; returns where the next channel starts.

        The editor lines the steps up itself: the positions only keep them apart until it does.
        """
        bodies = [text.strip() for text in (texts if isinstance(texts, list) else []) if isinstance(text, str)]
        bodies = list(dict.fromkeys(body for body in bodies if body))
        if not enabled or not bodies:
            return left
        if mode != "random":
            bodies = bodies[:1]
        bodies = bodies[:MAX_RANDOM_BRANCHES]
        source, row = "trigger", 220
        if len(bodies) > 1:
            source, row = f"{prefix}_pick", 440
            nodes.append(
                {
                    "id": source,
                    "type": "random",
                    "x": left,
                    "y": 220,
                    "data": {"count": len(bodies), "mode": "random"},
                }
            )
            edges.append({"from": "trigger", "to": source})
        for index, body in enumerate(bodies):
            step = f"{prefix}_{index}"
            nodes.append({"id": step, "type": node_type, "x": left, "y": row, "data": {"text": body}})
            edge = {"from": source, "to": step}
            if source != "trigger":
                edge["branch"] = str(index)
            edges.append(edge)
            left += 300
        return left

    beside = channel(
        "reply", "reply_comment", rule.public_reply_enabled, rule.public_reply_texts, rule.public_reply_mode, 0
    )
    channel("dm", "send_dm", rule.private_reply_enabled, rule.private_reply_texts, rule.private_reply_mode, beside)
    return {"nodes": nodes, "edges": edges}


def _message_source(data: Any) -> str:
    """The kind of message the message trigger answers, or ``""`` for every message."""
    from apps.automations.models import AutomationRule

    source = data.get("source") if isinstance(data, dict) else ""
    return source if source in AutomationRule.MessageSource.values else ""


def _ratings(data: Any) -> list[int]:
    """The review trigger's ticked stars, as sorted whole numbers from 1 to 5."""
    raw = data.get("ratings") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return []
    stars = {int(value) for value in raw if isinstance(value, int | str) and str(value).isdigit()}
    return sorted(stars & {1, 2, 3, 4, 5})


def instantiate_graph(graph: Any, *, prefix: str = "t") -> dict[str, Any]:
    """Copy a stored graph into one safe to drop onto a canvas, with fresh ids.

    Used when a template is applied. The copy is deep in the sense that matters
    — no node's ``data`` dict is shared with the source — because the template
    row stays in the library and must not change when the author edits the
    canvas they started from it.

    **Node ids are rewritten, and every edge is rewritten to match.** Template
    ids are whatever the operator's canvas produced (``trigger``, ``dm-k3f9s``),
    and those collide with the ids already on the author's canvas when a
    template is added to an existing drawing rather than an empty one. A
    collision does not fail loudly: it produces two nodes answering to one id,
    and the editor then moves both when one is dragged. Renaming on the way in
    is the only point where the two id spaces are both visible.

    Edges whose endpoints are not in the mapping are dropped rather than kept
    with a dangling id — the stored graph comes from a ``JSONField``, so a
    half-written edge is possible, and an edge to a node that does not exist
    draws a line to the canvas origin.

    ``branch`` is carried through untouched. It labels *which* output a wire
    leaves by ("true"/"false" on a condition, a button index on a message), and
    it is a property of the edge rather than a reference to a node id, so
    rewriting it would send taps down the wrong path.
    """
    nodes = _nodes(graph)

    # Positions survive the copy: the layout is most of what a template is
    # worth. Only the ids change.
    renamed: dict[str, str] = {}
    out_nodes: list[dict[str, Any]] = []
    for index, node in enumerate(nodes):
        old_id = node.get("id")
        new_id = f"{prefix}{index}-{node['type']}"
        if isinstance(old_id, str) and old_id:
            renamed[old_id] = new_id
        data = node.get("data")
        out_nodes.append(
            {
                "id": new_id,
                "type": node["type"],
                "x": node.get("x", 0),
                "y": node.get("y", 0),
                # ``dict(...)`` and not the dict itself: a shallow copy is
                # enough to stop the author's edits reaching the template row,
                # because the editor replaces values on ``data`` rather than
                # mutating what is under them.
                "data": dict(data) if isinstance(data, dict) else {},
            }
        )

    out_edges: list[dict[str, Any]] = []
    raw_edges = graph.get("edges") if isinstance(graph, dict) else None
    if isinstance(raw_edges, list):
        for edge in raw_edges:
            if not isinstance(edge, dict):
                continue
            source = renamed.get(edge.get("from"))
            target = renamed.get(edge.get("to"))
            if not source or not target:
                continue
            new_edge: dict[str, Any] = {"from": source, "to": target}
            branch = edge.get("branch")
            if branch not in (None, ""):
                new_edge["branch"] = branch
            out_edges.append(new_edge)

    return with_layout({"nodes": out_nodes, "edges": out_edges}, graph)


def _nodes(graph: Any) -> list[dict[str, Any]]:
    """Every well-formed node in a stored graph, in drawn order.

    Tolerant by necessity: ``graph`` is a ``JSONField`` written by a JavaScript
    editor, so a malformed entry is a front-end bug rather than an attack, and
    the right response is to compile what is readable instead of refusing the
    whole flow. An unreadable node simply contributes nothing.
    """
    if not isinstance(graph, dict):
        return []
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return []
    return [node for node in nodes if isinstance(node, dict) and isinstance(node.get("type"), str)]


def with_layout(graph: dict[str, Any], source: Any) -> dict[str, Any]:
    """``graph`` carrying ``source``'s ``layout`` when its steps were placed by hand.

    ``"manual"`` tells the editor to keep the stored positions; anything else,
    or nothing, lets it line the steps up itself, so only that value is kept.
    """
    if isinstance(source, dict) and source.get("layout") == "manual":
        graph["layout"] = "manual"
    return graph


def numeric_positions(nodes: list[Any]) -> list[Any]:
    """The posted nodes with ``x`` and ``y`` forced to finite numbers.

    The editor writes the coordinates into the SVG markup of the connecting
    lines, so a position that is not a number would be read there as markup.
    Anything else becomes 0 instead of refusing the save, like the rest of the
    tolerant reading of a graph. Entries that are not nodes pass through for
    :func:`_nodes` to skip.
    """
    return [
        {**node, "x": _coordinate(node.get("x")), "y": _coordinate(node.get("y"))} if isinstance(node, dict) else node
        for node in nodes
    ]


def _coordinate(value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    try:
        return value if math.isfinite(value) else 0
    except OverflowError:
        return 0


def unsupported_nodes(graph: Any) -> list[str]:
    """Node types present in this graph that the v1 engine will not run.

    Returned as a sorted list of types rather than node ids: the editor's
    message is about the *kind* of step ("buttons don't run yet"), and one
    message per node would repeat itself on a flow with four buttons.
    """
    found = {node["type"] for node in _nodes(graph) if node["type"] not in EXECUTABLE_NODE_TYPES}
    return sorted(found)


def _keyword_entries(data: Any, key: str = "keywords") -> list[dict[str, str]]:
    """One of the trigger node's keyword lists, in the ``{"text", "mode"}`` shape rules store.

    ``key`` selects the list: ``keywords`` to fire on, ``exclude_keywords`` to
    veto. Both carry identical rules and are read by the identical code path
    (``keywords.matches_any``), so they share this function for the reason
    ``forms.clean_keyword_list`` gives — two copies would drift, and the
    direction they drift in is "exclude accepts something include rejects",
    which is how a rule ends up with an exclude list that silently never
    matches.

    The canvas edits keywords as plain strings with one match mode for the whole
    node, because per-keyword match modes are a power-user control that would
    crowd a node the author meets first. The rule format is per-keyword, so the
    node's single mode is stamped onto each entry on the way out — which also
    means a rule hand-edited to mixed modes still round-trips through the node's
    own list without the canvas needing to render that difference.

    Blank and duplicate keywords are dropped here rather than passed to the
    form's cleaner, so the editor's own preview of "this fires on N keywords"
    matches what is saved.
    """
    if not isinstance(data, dict):
        return []
    mode = data.get("match_mode")
    if not isinstance(mode, str) or not mode:
        mode = "contains"
    raw = data.get(key)
    if not isinstance(raw, list):
        return []

    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for value in raw:
        # Accept both the canvas's plain strings and the rule's dict shape, so a
        # graph written by an import or an older editor build still compiles.
        if isinstance(value, dict):
            text = value.get("text")
            entry_mode = value.get("mode") if isinstance(value.get("mode"), str) else mode
        else:
            text = value
            entry_mode = mode
        if not isinstance(text, str) or not text.strip():
            continue
        text = text.strip()
        fingerprint = text.casefold()
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        entries.append({"text": text, "mode": entry_mode})
    return entries


def _has_buttons(node: dict[str, Any]) -> bool:
    """Whether this node carries at least one button."""
    data = node.get("data")
    return isinstance(data, dict) and bool(data.get("buttons"))


def _has_image(node: dict[str, Any]) -> bool:
    """Whether this node carries a card image."""
    data = node.get("data")
    return isinstance(data, dict) and bool(data.get("image_url"))


#: What stands in the rule's private texts for a step that sends no words (an
#: audio, a card with no caption). The matcher only lets a rule run when its
#: texts hold something that is not blank, so a flow made of such steps needs
#: one. It is never sent: these steps always run on the step-by-step engine,
#: which reads each step from the canvas.
WORDLESS_STEP = "[no text]"


def _has_audio(node: dict[str, Any]) -> bool:
    """Whether an audio step has its audio chosen."""
    data = node.get("data")
    return isinstance(data, dict) and bool(data.get("audio_url"))


def _node_text(node: dict[str, Any]) -> str:
    """One message node's body, trimmed. Empty means the author left it blank."""
    data = node.get("data")
    if not isinstance(data, dict):
        return ""
    text = data.get("text")
    if not isinstance(text, str):
        return ""
    return text.strip()


def compile_graph(graph: Any, *, private_replies: bool = True, public_replies: bool = True) -> CompiledFlow:
    """Compile a drawn canvas into the rule fields the engine executes.

    ``private_replies`` is whether the post's platform can answer a comment in
    private (``matching.PRIVATE_REPLY_PLATFORMS``). Without it only the trigger
    and the comment replies compile: the message, card and condition steps stay
    in the drawing and are reported as not running.

    ``public_replies`` is whether there is something to answer in public. A
    flow started by a private message has none: its comment reply steps stay
    in the drawing and are reported as not running.

    Never raises. The input is a ``JSONField`` filled in by a browser, and the
    caller is a view saving somebody's work — a malformed graph must degrade to
    "this flow has nothing to send" (which the editor already knows how to
    report) rather than to a 500 that loses the drawing.

    The trigger node is read for keywords and the top-level rule; message nodes
    are read in drawn order. **Edges are deliberately not walked.** With three
    executable node types and no per-conversation state, the engine fires the
    public reply and the DM as two independent halves regardless of how they are
    connected, so honouring edge order would imply a sequencing the runtime does
    not perform. Edges are stored and drawn; they become load-bearing when a
    multi-step engine makes them so.
    """
    compiled = CompiledFlow()
    nodes = _nodes(graph)

    for node in nodes:
        if node["type"] not in TRIGGER_NODE_TYPES:
            continue
        data = node.get("data")
        if node["type"] == "trigger_review":
            compiled.review_ratings = _ratings(data)
            break
        compiled.include_keywords = _keyword_entries(data)
        compiled.exclude_keywords = _keyword_entries(data, "exclude_keywords")
        if node["type"] == "trigger_message":
            compiled.message_source = _message_source(data)
            compiled.first_message_only = isinstance(data, dict) and bool(data.get("first_message_only"))
        elif isinstance(data, dict):
            compiled.top_level_only = bool(data.get("top_level_only"))
        # First trigger wins. A second one is a drawing the engine cannot
        # express (one rule, one keyword set), and it is reported below.
        break

    public_texts: list[str] = []
    private_texts: list[str] = []
    blank_nodes = 0
    for node in nodes:
        if node["type"] == "reply_comment" and public_replies:
            text = _node_text(node)
            if text:
                public_texts.append(text)
            else:
                blank_nodes += 1
        elif node["type"] in {"send_dm", "send_card"} and private_replies:
            text = _node_text(node)
            if text:
                private_texts.append(text)
            elif _has_buttons(node) or _has_image(node):
                # A card with an image and buttons but no caption is a complete
                # message, not a blank step — counting it as empty would warn
                # the author about a node that works.
                private_texts.append(WORDLESS_STEP if node["type"] == "send_card" else " ")
            else:
                blank_nodes += 1
        elif node["type"] == "send_audio" and private_replies:
            if _has_audio(node):
                private_texts.append(WORDLESS_STEP)
            else:
                blank_nodes += 1

    # Deduplicate while preserving the order the author drew. Two identical
    # bodies in ``random`` mode would skew the pick without the author being
    # able to see why.
    public_texts = list(dict.fromkeys(public_texts))[:MAX_REPLY_NODES]
    private_texts = list(dict.fromkeys(private_texts))[:MAX_REPLY_NODES]

    compiled.public_reply_enabled = bool(public_texts)
    compiled.public_reply_texts = public_texts
    # Several bodies on one channel can only mean "vary between these" — the
    # engine sends one. ``static`` would silently use the first and ignore the
    # rest, which reads as the later nodes being broken.
    compiled.public_reply_mode = "random" if len(public_texts) > 1 else "static"

    compiled.private_reply_enabled = bool(private_texts)
    compiled.private_reply_texts = private_texts
    compiled.private_reply_mode = "random" if len(private_texts) > 1 else "static"

    compiled.warnings = _warnings(
        graph,
        nodes=nodes,
        public_count=len(public_texts),
        private_count=len(private_texts),
        blank_nodes=blank_nodes,
    )
    if not private_replies:
        if any(
            node["type"] in {"send_dm", "send_card", "send_audio", "condition", "delay", "webhook"} for node in nodes
        ):
            compiled.warnings.insert(
                0,
                _(
                    "This channel has no private messages: only the comment replies are sent. "
                    "The message, card, condition, wait and webhook steps do not run."
                ),
            )
        return compiled
    if not public_replies:
        # The person wrote first, so every message of the flow can be
        # delivered: the single private reply a comment allows is not at stake.
        if any(node["type"] == "reply_comment" for node in nodes):
            compiled.warnings.insert(0, _("This flow answers private messages: the comment reply steps do not run."))
        return compiled
    compiled.activation_error = activation_error(graph)
    if compiled.activation_error:
        compiled.warnings.insert(0, compiled.activation_error)
    return compiled


def has_random_step(graph: Any) -> bool:
    """Whether this drawing sends comments down one of several paths at random."""
    return any(node["type"] == "random" for node in _nodes(graph))


def has_wait_step(graph: Any) -> bool:
    """Whether this drawing pauses a branch: a wait, a reply button, a message that waits for an answer."""
    return any(node["type"] == "delay" or _holds_the_run(node) for node in _nodes(graph))


def public_reply_texts(graph: Any, seed: str, row: Any = None, *, waits: bool = False) -> list[str]:
    """The comment replies one comment can get, given the output its random steps take.

    ``seed`` is the comment's id and ``row`` its claim: ``engine.random_branch``
    works the output out from them, so this agrees with the private walk of the
    same comment.

    The public reply is otherwise picked among every reply step of the drawing,
    whatever they are connected to. Only the steps that sit behind an output
    this comment did not take are left out; a reply reachable some other way,
    or not connected at all, counts as before.

    A random step is only asked for its output when the comment gets to it: one
    that goes through its outputs in order moves on with every comment it is
    asked about.

    With ``waits``, what sits behind a pause is left out as well — a ``delay``
    step, a message's button, its answer or the lack of one: the graph executor
    posts that reply when the pause ends, and this is the reply posted the
    moment the comment arrives.
    """
    from apps.automations.engine import _nodes_by_id, random_branch

    nodes = _nodes_by_id(graph)
    raw_edges = graph.get("edges") if isinstance(graph, dict) else None
    edges = [
        edge
        for edge in (raw_edges if isinstance(raw_edges, list) else [])
        if isinstance(edge, dict) and edge.get("from") in nodes and edge.get("to") in nodes
    ]
    taken: dict[str, str] = {}

    def follows(edge: dict[str, Any]) -> bool:
        """Whether the comment goes down this edge when it reaches the edge's source."""
        source = edge["from"]
        if nodes[source]["type"] in {"delay", "end"}:
            return not (waits or nodes[source]["type"] == "end")
        if nodes[source]["type"] in {"send_dm", "send_card"} and edge.get("branch"):
            return not waits
        if nodes[source]["type"] != "random":
            return True
        if source not in taken:
            taken[source] = random_branch(graph, nodes[source], seed, row)
        return str(edge.get("branch") or "") == taken[source]

    def reach(starts: list[str], *, only_taken: bool) -> set[str]:
        seen: set[str] = set()
        stack = list(starts)
        while stack:
            node_id = stack.pop()
            if node_id in seen:
                continue
            seen.add(node_id)
            stack.extend(edge["to"] for edge in edges if edge["from"] == node_id and (not only_taken or follows(edge)))
        return seen

    targets = {edge["to"] for edge in edges}
    on_the_path = reach([node_id for node_id in nodes if node_id not in targets], only_taken=True)
    not_taken = [edge["to"] for edge in edges if edge["from"] in on_the_path and not follows(edge)]
    off_the_path = reach(not_taken, only_taken=False) - on_the_path

    texts = [
        _node_text(node)
        for node in _nodes(graph)
        if node["type"] == "reply_comment" and node.get("id") not in off_the_path and _node_text(node)
    ]
    return list(dict.fromkeys(texts))[:MAX_REPLY_NODES]


def _holds_the_run(node: dict[str, Any]) -> bool:
    """Whether the run parks on this message: it waits for an answer, or carries a reply button."""
    if node.get("type") not in {"send_dm", "send_card"}:
        return False
    data = node.get("data")
    if isinstance(data, dict) and data.get("wait_reply"):
        return True
    buttons = data.get("buttons") if isinstance(data, dict) else None
    if not isinstance(buttons, list):
        return False
    return any(
        isinstance(button, dict)
        and button.get("type") == "reply"
        and isinstance(button.get("title"), str)
        and button["title"].strip()
        for button in buttons
    )


def opening_private_messages(graph: Any) -> int:
    """How many private messages this drawing sends before the person has answered.

    Meta accepts a single private reply per comment; anything further is only
    deliverable once the person writes back or taps a button. The walk mirrors
    the graph executor's first wake: every unlabelled edge is followed — a
    message's buttons and its answer are labelled, so what hangs on them is
    left out — and a condition contributes its heavier side because only one
    of them runs.
    """
    from apps.automations.actions import _first_step_id
    from apps.automations.engine import _DM_NODE_TYPES, _next_node_ids, _nodes_by_id, random_branches

    nodes = _nodes_by_id(graph)

    def walk(node_ids: list[str], seen: set[str]) -> int:
        total = 0
        for node_id in node_ids:
            node = nodes.get(node_id)
            if node is None or node_id in seen:
                continue
            seen.add(node_id)
            node_type = node["type"]
            if node_type == "condition":
                total += max(
                    walk(_next_node_ids(graph, node_id, branch=branch), set(seen)) for branch in ("true", "false")
                )
                continue
            if node_type == "random":
                # One output runs per comment, so the heaviest one is the bound.
                total += max(
                    (
                        walk(_next_node_ids(graph, node_id, branch=branch), set(seen))
                        for branch in random_branches(graph, node) or [""]
                    ),
                )
                continue
            if node_type in _DM_NODE_TYPES and (_node_text(node) or _has_buttons(node) or _has_image(node)):
                total += 1
            total += walk(_next_node_ids(graph, node_id), seen)
        return total

    start = _first_step_id(graph) if isinstance(graph, dict) else ""
    return walk([start], set()) if start else 0


def activation_error(graph: Any) -> str:
    """The reason this drawing must stay off, or ``""`` when it may run.

    Only asked of drawings the graph executor walks: the two-channel path sends
    one private reply however many message steps were drawn.
    """
    if not _is_sequential(_nodes(graph), graph) or opening_private_messages(graph) <= 1:
        return ""
    return _(
        "This flow sends more than one private message before the person answers, and Instagram and "
        "Facebook only deliver the first. Put everything in one message, or add a reply button to the "
        "first message and connect the next ones to it."
    )


def _is_sequential(nodes: list[dict[str, Any]], graph: Any = None) -> bool:
    """Whether this drawing is one the graph executor runs step by step.

    The editor's half of ``actions._runs_as_graph``, asked of an unsaved
    drawing rather than a saved rule. The two must agree about which engine a
    flow uses, because the answer changes what the author is told: a sequential
    flow sends its messages in order, a two-channel one picks one at random.

    Restated rather than imported for the same reason ``rule_can_act`` is —
    that function reads a persisted rule and this one reads a graph — and the
    cost of a disagreement is only a warning that is wrong, never a send.
    """
    message_nodes = 0
    for node in nodes:
        node_type = node.get("type")
        if node_type in {"condition", "random", "send_card", "send_audio", "delay", "webhook"}:
            return True
        if node_type in {"send_dm", "reply_comment"}:
            message_nodes += 1
            data = node.get("data")
            if _has_buttons(node) or (isinstance(data, dict) and data.get("wait_reply")):
                return True
    if message_nodes > 2:
        return True
    # A node wired to two successors fans out, which only the graph executor
    # walks. Mirrors ``actions._fans_out``.
    edges = (graph or {}).get("edges") if isinstance(graph, dict) else None
    if isinstance(edges, list):
        seen: set[str] = set()
        for edge in edges:
            if not isinstance(edge, dict) or edge.get("branch"):
                continue
            source = edge.get("from")
            if not isinstance(source, str) or not source:
                continue
            if source in seen:
                return True
            seen.add(source)
    return False


def _warnings(
    graph: Any,
    *,
    nodes: list[dict[str, Any]],
    public_count: int,
    private_count: int,
    blank_nodes: int,
) -> list[str]:
    """What is true about this drawing but not visible in the compiled result.

    Each one names a specific way the canvas and the runtime disagree, in the
    author's words rather than the engine's. They are warnings and not errors
    because every one of them describes a flow that still saves and still runs —
    just not in the shape the drawing suggests.
    """
    warnings: list[str] = []

    inert = unsupported_nodes(graph)
    if inert:
        known = [name for name in inert if name in KNOWN_INERT_NODE_TYPES]
        if known:
            warnings.append("These steps are saved but will not run yet: " + ", ".join(known) + ".")
        unknown = [name for name in inert if name not in KNOWN_INERT_NODE_TYPES]
        if unknown:
            warnings.append("These steps were not recognised and will not run: " + ", ".join(unknown) + ".")

    triggers = sum(1 for node in nodes if node["type"] in TRIGGER_NODE_TYPES)
    if triggers == 0:
        warnings.append("This flow has no trigger, so nothing will start it.")
    elif triggers > 1:
        warnings.append("Only the first trigger is used; the others are ignored.")

    # The "picked at random" wording only applies to the two-channel path. A
    # flow the graph executor runs sends its messages in order, following the
    # edges, so telling its author they are randomised would describe the
    # opposite of what happens. ``actions._runs_as_graph`` owns that decision;
    # this mirrors its question rather than importing it, because that function
    # reads a saved rule and this one has only the drawing.
    sequential = _is_sequential(nodes, graph)
    if public_count > 1 and not sequential:
        warnings.append(f"The {public_count} comment replies are sent one at a time, picked at random.")
    if private_count > 1 and not sequential:
        warnings.append(f"The {private_count} direct messages are sent one at a time, picked at random.")
    if blank_nodes:
        warnings.append(f"{blank_nodes} message step(s) are empty and were skipped.")
    from apps.automations import webhooks

    wrong = {problem for node in nodes if node["type"] == "webhook" for problem in webhooks.problems(node.get("data"))}
    if "address" in wrong:
        warnings.append(_("A webhook step has no valid https address and will not be called."))
    if "headers" in wrong:
        warnings.append(_("A webhook step has a header that cannot be sent; it is left out of the call."))
    if "body" in wrong:
        warnings.append(_("A webhook step's body is not valid JSON; the standard content is sent instead."))

    return warnings
