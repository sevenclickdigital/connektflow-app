"""Store every Instagram direct message under the Graph API's id, and merge the pairs filed twice.

A webhook names a message "new_ig_dm_item:<...>" and a poll "ig_dm_item:<...>"
(``providers.meta_messaging.canonical_instagram_mid``), so the same message
was stored once per delivery. The webhook's row is the older one and holds the
conversation's work (replies, notes, status, assignee): it stays and takes the
API's id, and the poll's copy gives it its replies, notes, child messages and
reaction before going.

Only rows are touched, a few dozen of them, in one transaction. The previous
release keeps working against them: until it is replaced it may file a webhook
message under the old form again, which the next run of this function (or the
poll's copy) does not undo, an accepted leftover of a minutes-long window.
"""

import base64
import binascii

from django.db import migrations

WEBHOOK_PREFIX = "new_ig_dm_item:"
API_PREFIX = "ig_dm_item:"


def canonical(mid: str) -> str:
    """A copy of ``canonical_instagram_mid``, frozen with this migration."""
    plain, index = [], 0
    while index < len(mid):
        pair = mid[index : index + 2]
        if pair in ("ZA", "ZD"):
            plain.append("Z" if pair == "ZA" else "=")
            index += 2
        else:
            plain.append(mid[index])
            index += 1
    try:
        decoded = base64.b64decode("".join(plain), validate=True).decode("ascii")
    except (binascii.Error, ValueError):
        return mid
    if not decoded.startswith(WEBHOOK_PREFIX):
        return mid
    api_form = API_PREFIX + decoded[len(WEBHOOK_PREFIX) :]
    return base64.b64encode(api_form.encode("ascii")).decode("ascii").replace("Z", "ZA").replace("=", "ZD")


def merge_instagram_ids(apps, schema_editor):
    InboxMessage = apps.get_model("inbox", "InboxMessage")
    InboxReply = apps.get_model("inbox", "InboxReply")
    InternalNote = apps.get_model("inbox", "InternalNote")

    rows = InboxMessage.objects.filter(
        social_account__platform__in=["instagram", "instagram_login"], message_type="dm"
    ).order_by("created_at")
    for kept in rows.iterator():
        api_id = canonical(kept.platform_message_id)
        if api_id == kept.platform_message_id:
            continue
        twin = (
            InboxMessage.objects.filter(social_account_id=kept.social_account_id, platform_message_id=api_id)
            .exclude(pk=kept.pk)
            .first()
        )
        if twin is not None:
            InboxReply.objects.filter(inbox_message_id=twin.pk).update(inbox_message_id=kept.pk)
            InternalNote.objects.filter(inbox_message_id=twin.pk).update(inbox_message_id=kept.pk)
            InboxMessage.objects.filter(parent_message_id=twin.pk).update(parent_message_id=kept.pk)
            reaction = (twin.extra or {}).get("team_reaction")
            if reaction and not (kept.extra or {}).get("team_reaction"):
                kept.extra = {**(kept.extra or {}), "team_reaction": reaction}
            twin.delete()
        kept.platform_message_id = api_id
        kept.save(update_fields=["platform_message_id", "extra"])


class Migration(migrations.Migration):
    dependencies = [
        ("inbox", "0010_cleared_conversation"),
    ]

    operations = [
        migrations.RunPython(merge_instagram_ids, migrations.RunPython.noop),
    ]
