"""Which brands an OAuth (MCP) caller reaches.

Two models. :class:`AgentAccess` is the one in force: the brands a person
ticked for their agents, shared by every app they connected.
:class:`OAuthWorkspaceBinding` decides for a person who never chose: one brand
per grant.

About the binding:

A person approves a client while one brand is open; everything that grant
leads to — the authorization code, each access token and each refresh token
the rotation mints — acts on that brand only, whatever they open in the
browser afterwards. One row per credential, so the binding is read with the
token itself and is copied forward when a code is exchanged or a refresh
token rotates (``apps.oauth_server.validator``).

A credential with no row predates the binding and keeps following the user's
last opened brand (``apps.oauth_server.services.oauth_membership``).

The links to django-oauth-toolkit's tables carry no database constraint: a
release that does not know this table can still delete grants and tokens
while it is being deployed, and the ORM cascade cleans up after it in the
releases that do. Ids of those tables are never reused, so an orphaned row
can never be read as another credential's binding.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from oauth2_provider.settings import oauth2_settings


class AgentAccess(models.Model):
    """The brands a person lets their connected apps (MCP clients) work on.

    One row per person, written by the consent screen and by the "AI agents"
    page of the account. While it exists it decides alone: every OAuth token
    of the person reaches the brands in ``workspaces`` they are still a
    member of, whatever brand each token was approved for. A row with no
    brand left is a person who withdrew the access. No row is a person who
    never chose, whose tokens keep their :class:`OAuthWorkspaceBinding`.

    API keys are not concerned: a key carries its own brand.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="agent_access",
    )
    workspaces = models.ManyToManyField(
        "workspaces.Workspace",
        related_name="agent_accesses",
        blank=True,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "oauth_server_agent_access"

    def __str__(self) -> str:
        return f"Agent access of user {self.user_id}"


class OAuthWorkspaceBinding(models.Model):
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="oauth_bindings",
    )
    grant = models.OneToOneField(
        oauth2_settings.GRANT_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        db_constraint=False,
        related_name="workspace_binding",
    )
    access_token = models.OneToOneField(
        oauth2_settings.ACCESS_TOKEN_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        db_constraint=False,
        related_name="workspace_binding",
    )
    refresh_token = models.OneToOneField(
        oauth2_settings.REFRESH_TOKEN_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        db_constraint=False,
        related_name="workspace_binding",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "oauth_server_workspace_binding"
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(grant__isnull=False, access_token__isnull=True, refresh_token__isnull=True)
                    | models.Q(grant__isnull=True, access_token__isnull=False, refresh_token__isnull=True)
                    | models.Q(grant__isnull=True, access_token__isnull=True, refresh_token__isnull=False)
                ),
                name="oauth_binding_exactly_one_credential",
            )
        ]

    def __str__(self) -> str:
        return f"OAuth binding to workspace {self.workspace_id}"
