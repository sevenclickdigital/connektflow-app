"""What the MCP server keeps between two calls."""

from __future__ import annotations

import uuid

from django.db import models

from apps.common.managers import WorkspaceScopedModel


class PendingBatch(WorkspaceScopedModel):
    """Several runs of one writing action, shown to the user as one table and awaiting their yes.

    The confirmation of a single call keeps nothing: its token carries the
    arguments, signed (``apps.mcp.confirmation``). The entries of a batch are too
    long to travel that way, since the agent has to write the token back without
    a slip, so they stay here and the token is this row's id. The row holds what
    a single call's token is signed with (the action, the brand, the connection),
    runs once (``claimed_at``) and keeps what each entry answered, for a call that
    comes back because its answer was lost on the way.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tool = models.CharField(max_length=64)
    # The connection that asked, as ``confirmation._scope`` names it.
    caller = models.CharField(max_length=64)
    # The arguments of each run, as the table showed them.
    entries = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    # Set by the confirmed call that runs the batch.
    claimed_at = models.DateTimeField(null=True, blank=True)
    # What each entry answered, once all of them ran.
    results = models.JSONField(null=True, blank=True)

    class Meta:
        db_table = "mcp_server_pending_batch"
