"""What each platform can automate, for the "new rule" chooser.

The chooser offers the connected accounts a rule can run on, and under them
says what else exists: the networks a rule could run on once an account is
connected, and the ones that have no automation yet. Whether a platform can
automate is asked in one place here rather than as a template branch, because
the answer is a property of the platform's API — a webhook to match on and an
endpoint to answer through — and not of how the list happens to be drawn.

A request that names an account of a platform without automation is refused
by :func:`channel_support`.
"""

from __future__ import annotations

from django.utils.translation import gettext_lazy as _

from apps.automations import matching

#: Platforms whose automation is a comment on a post. These have both halves
#: the engine needs, and are the only ones a rule can run on today. Sourced
#: from ``matching`` so the chooser and the matcher can never disagree.
COMMENT_PLATFORMS = matching.COMMENT_PLATFORMS

#: Platforms whose automation answers a review of the business instead of a
#: comment on a post: no post to pick, no private reply, a rule per account.
REVIEW_PLATFORMS = matching.REVIEW_PLATFORMS

#: Said when a request names an account of any other platform. Most platforms
#: have no comment webhook at all, and nothing is pending for them.
UNSUPPORTED_REASON = _("This channel doesn't support automations")

#: What kind of account each automatable platform connects, said next to the
#: platform's name so two accounts with the same name can be told apart.
ACCOUNT_KINDS = {
    "facebook": _("Page"),
    "instagram": _("Professional profile"),
    "instagram_login": _("Professional profile"),
    "threads": _("Profile"),
    "google_business": _("Business profile"),
}


#: What can start a flow, in the order the chooser offers it. ``key`` is
#: ``comment`` for the flow that hangs on a post, ``message`` for every private
#: message, or the ``AutomationRule.MessageSource`` of one kind of message.
TRIGGERS = (
    {
        "key": "comment",
        "label": _("Comment on a post"),
        "hint": _("Someone comments on a post of this channel."),
        "platforms": COMMENT_PLATFORMS,
    },
    {
        "key": "message",
        "label": _("Message in the direct"),
        "hint": _("Someone sends this account a private message. Good for a welcome, or for answering keywords."),
        "platforms": matching.MESSAGE_SOURCE_PLATFORMS[""],
    },
    {
        "key": "story_reply",
        "label": _("Reply to a story"),
        "hint": _("Someone answers one of this account's stories."),
        "platforms": matching.MESSAGE_SOURCE_PLATFORMS["story_reply"],
    },
    {
        "key": "story_mention",
        "label": _("Mention in a story"),
        "hint": _("Someone mentions this account in their own story."),
        "platforms": matching.MESSAGE_SOURCE_PLATFORMS["story_mention"],
    },
    {
        "key": "share",
        "label": _("Post shared in the direct"),
        "hint": _("Someone sends this account a post or a reel in a private message."),
        "platforms": matching.MESSAGE_SOURCE_PLATFORMS["share"],
    },
    {
        "key": "ad",
        "label": _("Click on an ad"),
        "hint": _("Someone starts a conversation from an ad that opens the direct."),
        "platforms": matching.MESSAGE_SOURCE_PLATFORMS["ad"],
    },
)


def triggers_by_platform(platforms) -> list[dict]:
    """For each of ``platforms``, the triggers that platform has, in display order."""
    return [
        {
            "platform": platform,
            "triggers": [
                {"key": trigger["key"], "label": trigger["label"], "hint": trigger["hint"]}
                for trigger in TRIGGERS
                if platform in trigger["platforms"]
            ],
        }
        for platform in sorted(set(platforms))
    ]


def channel_support(platform: str) -> tuple[bool, str]:
    """``(can_automate, reason)`` for one platform.

    ``reason`` is empty when the platform is supported — there is nothing to
    explain about a channel that works.
    """
    if platform in COMMENT_PLATFORMS or platform in REVIEW_PLATFORMS:
        return True, ""
    return False, str(UNSUPPORTED_REASON)


def choosable_accounts(workspace):
    """The connected accounts in ``workspace`` a rule can run on, annotated for the chooser."""
    from apps.social_accounts.models import SocialAccount

    accounts = (
        SocialAccount.objects.for_workspace(workspace.id)
        .publishable()
        .filter(
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
            platform__in={*COMMENT_PLATFORMS, *REVIEW_PLATFORMS},
        )
        .order_by("platform", "account_name")
    )
    return [
        {
            "account": account,
            "kind": ACCOUNT_KINDS.get(account.platform, ""),
            # False where a comment is answered in public only (Threads).
            "private_replies": account.platform in matching.PRIVATE_REPLY_PLATFORMS,
            # True where the rule answers reviews: the chooser opens the
            # review flow's canvas instead of asking for a post.
            "reviews": account.platform in REVIEW_PLATFORMS,
        }
        for account in accounts
    ]


def other_channels(connected_platforms) -> list[dict]:
    """The platforms the chooser shows without offering: ``{"platform", "label", "status"}``.

    ``status`` is ``"connect"`` for a network a rule can run on that has no
    connected account among ``connected_platforms``, and ``"soon"`` for a
    platform without automation, connected or not. Platforms hidden from the
    connect page are left out; two routes to the same network are one row.
    """
    from apps.social_accounts.models import PlatformVisibility

    same_network = PlatformVisibility.SAME_NETWORK
    connected = {same_network.get(platform, platform) for platform in connected_platforms}
    to_connect, soon, seen = [], [], set()
    for platform, label in PlatformVisibility.visible_choices():
        network = same_network.get(platform, platform)
        if not channel_support(platform)[0]:
            soon.append({"platform": platform, "label": label, "status": "soon"})
        elif network not in connected and network not in seen:
            seen.add(network)
            to_connect.append({"platform": platform, "label": label, "status": "connect"})
    return to_connect + soon
