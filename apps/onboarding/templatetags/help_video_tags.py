from django import template

from apps.onboarding import agent_prompts
from apps.onboarding.help_videos import video_for_page

register = template.Library()


@register.simple_tag
def page_help_video(page):
    """``{% page_help_video tab as help_video %}``: the page's "See how it
    works" video ({"embed_url", "video_url"}) or None. One query per banner."""
    return video_for_page(page)


@register.simple_tag(takes_context=True)
def page_agent_prompts(context, page):
    """``{% page_agent_prompts tab as agent_prompts %}``: what the request
    builder of a page's banner reads (``agent_prompts.builder``) for the brand
    being viewed, or None when the page has no request to offer."""
    request = context.get("request")
    workspace = getattr(request, "workspace", None)
    return agent_prompts.builder(agent_prompts.published(page), [workspace] if workspace else [])
