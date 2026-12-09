"""Staff-only URLs for the pages' tutorials (video and text) and for the
requests customers hand to their AI agent.

A separate module and namespace from ``urls.py`` for the same reason
``apps.billing.staff_urls`` is: these paths carry no ``workspace_id``.
Access is enforced in the views.
"""

from django.urls import path

from . import staff_views

app_name = "onboarding_staff"

urlpatterns = [
    path("", staff_views.help_videos_list, name="help_videos"),
    path("save/", staff_views.help_video_save, name="help_video_save"),
    path("agent-requests/", staff_views.agent_prompt_list, name="agent_prompts"),
    path("agent-requests/new/", staff_views.agent_prompt_edit, name="agent_prompt_new"),
    path("agent-requests/<int:prompt_id>/", staff_views.agent_prompt_edit, name="agent_prompt_edit"),
    path("agent-requests/<int:prompt_id>/delete/", staff_views.agent_prompt_delete, name="agent_prompt_delete"),
    # Last: it takes any single word after the prefix as a page.
    path("<slug:page>/", staff_views.tutorial_edit, name="tutorial_edit"),
]
