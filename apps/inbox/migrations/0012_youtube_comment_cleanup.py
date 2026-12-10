"""Bring the stored YouTube comments to the shape the poll files them in.

Three things the poll once did differently are undone on the rows it left:

* a comment the channel itself wrote goes, with the notifications raised for
  it: it was filed as a message the channel received;
* a comment takes its video as ``stored_post_id``, the key a conversation is
  split on, so a person's comments on two videos stop sharing one;
* a body still in the HTML the API answers by default becomes plain text. Only
  a row that still has ``comment_id`` is one: the periodic refresh rewrites
  ``extra`` without it and already stores plain text.

Only rows are touched, in one transaction, and the function can run again.
The previous release keeps working against them: until it is replaced it may
file a comment the old way again, which is not undone, an accepted leftover of
a minutes-long window.
"""

import html
import re

from django.db import migrations
from django.db.models import F

TAG = re.compile(r"<[^>]+>")
LINE_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)


def plain_text(body: str) -> str:
    return html.unescape(TAG.sub("", LINE_BREAK.sub("\n", body)))


def tidy_youtube_comments(apps, schema_editor):
    InboxMessage = apps.get_model("inbox", "InboxMessage")
    Notification = apps.get_model("notifications", "Notification")

    comments = InboxMessage.objects.filter(social_account__platform="youtube", message_type="comment")

    # A new video's notice is filed under the channel's id too, and is no comment.
    own = (
        comments.exclude(sender_handle="")
        .filter(sender_handle=F("social_account__account_platform_id"))
        .exclude(extra__has_key="entry_id")
    )
    own_ids = [str(pk) for pk in own.values_list("pk", flat=True)]
    for offset in range(0, len(own_ids), 500):
        batch = own_ids[offset : offset + 500]
        Notification.objects.filter(data__message_id__in=batch).delete()
        InboxMessage.objects.filter(pk__in=batch).delete()

    for comment in comments.iterator():
        extra = comment.extra or {}
        changed = []
        video_id = extra.get("video_id")
        if video_id and not extra.get("stored_post_id"):
            comment.extra = {**extra, "stored_post_id": video_id}
            changed.append("extra")
        if "comment_id" in extra:
            body = plain_text(comment.body or "")
            if body != comment.body:
                comment.body = body
                changed.append("body")
        if changed:
            comment.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [
        ("inbox", "0011_instagram_message_ids"),
        # The models that point at an inbox message, so deleting one clears them.
        ("automations", "0001_initial"),
        ("notifications", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(tidy_youtube_comments, migrations.RunPython.noop),
    ]
