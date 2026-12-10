"""URL patterns for comment automations.

Mounted under ``/workspace/<workspace_id>/automations/`` from ``config.urls``, so
every view takes ``workspace_id`` and the RBAC middleware resolves workspace
context before any of them run.
"""

from django.urls import path

from . import flow_views, template_views, views

app_name = "automations"

urlpatterns = [
    # The per-post flow builder, keyed by ``PlatformPost`` rather than by rule:
    # the canvas is reached from a post (in the composer or after publishing),
    # and the flow it edits may not exist yet when the URL is first opened.
    path(
        "post/<uuid:platform_post_id>/flow/",
        flow_views.flow_builder,
        name="flow_builder",
    ),
    path(
        "post/<uuid:platform_post_id>/flow/save/",
        flow_views.flow_save,
        name="flow_save",
    ),
    path(
        "post/<uuid:platform_post_id>/flow/toggle/",
        flow_views.flow_toggle,
        name="flow_toggle",
    ),
    path(
        "post/<uuid:platform_post_id>/flow/delete/",
        flow_views.flow_delete,
        name="flow_delete",
    ),
    # Workspace-scoped rather than per-post: the library belongs to the
    # workspace, and the picker asks the same question whichever flow is open.
    path("media/", flow_views.flow_media, name="flow_media"),
    path("audio/", flow_views.flow_audio, name="flow_audio"),
    path("audio/upload/", flow_views.flow_audio_upload, name="flow_audio_upload"),
    path("audio/picker/", flow_views.flow_audio_picker, name="flow_audio_picker"),
    # The template picker reads the product-wide library, so like the media
    # endpoint above it is workspace-scoped only for the permission check —
    # what it returns is the same for every workspace.
    path("templates/", template_views.template_picker, name="template_picker"),
    # "New rule": the builder before it knows what it answers for. Has no
    # post in the URL because choosing one is what this screen is for.
    path("new/", flow_views.flow_new, name="flow_new"),
    path(
        "new/<uuid:account_id>/posts/",
        flow_views.flow_choose_posts,
        name="flow_choose_posts",
    ),
    # A rule that answers reviews belongs to a business profile, not to a post.
    path("reviews/<uuid:account_id>/create/", flow_views.review_flow_new, name="review_create"),
    path("reviews/<uuid:account_id>/save/", flow_views.review_flow_save, name="review_flow_save"),
    path("reviews/flow/<uuid:rule_id>/", flow_views.review_flow, name="review_flow"),
    path("reviews/flow/<uuid:rule_id>/toggle/", flow_views.review_flow_toggle, name="review_flow_toggle"),
    # A rule that answers private messages belongs to the account that receives them.
    path("messages/<uuid:account_id>/create/", flow_views.message_flow_new, name="message_create"),
    path("messages/<uuid:account_id>/save/", flow_views.message_flow_save, name="message_flow_save"),
    path("messages/flow/<uuid:rule_id>/", flow_views.message_flow, name="message_flow"),
    path("messages/flow/<uuid:rule_id>/toggle/", flow_views.message_flow_toggle, name="message_flow_toggle"),
    # A rule that answers the comments on every post of a channel belongs to the channel.
    path("channel/<uuid:account_id>/create/", flow_views.channel_flow_new, name="channel_create"),
    path("channel/<uuid:account_id>/save/", flow_views.channel_flow_save, name="channel_flow_save"),
    path("channel/flow/<uuid:rule_id>/", flow_views.channel_flow, name="channel_flow"),
    path("channel/flow/<uuid:rule_id>/toggle/", flow_views.channel_flow_toggle, name="channel_flow_toggle"),
    path("", views.rule_list, name="list"),
    path("create/", views.rule_create, name="create"),
    path("<uuid:rule_id>/edit/", views.rule_edit, name="edit"),
    path("<uuid:rule_id>/toggle/", views.rule_toggle, name="toggle"),
    path("<uuid:rule_id>/delete/", views.rule_delete, name="delete"),
    # POST-only, and a read despite that: the dry run writes nothing. It is POST
    # because it submits the (possibly unsaved) form state and because a GET
    # would be prefetchable.
    path("<uuid:rule_id>/test/", views.rule_test, name="test"),
    path("log/", views.log_list, name="log"),
    path("log/<uuid:log_id>/", views.log_detail, name="log_detail"),
]
