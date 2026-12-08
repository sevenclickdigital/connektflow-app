"""What a visitor reaches: a brand's page and the endpoint its clicks are counted at."""

from django.urls import re_path

from . import public_views

app_name = "bio_public"

urlpatterns = [
    re_path(r"^(?P<slug>[-a-zA-Z0-9_]+)/?$", public_views.page, name="page"),
    re_path(r"^(?P<slug>[-a-zA-Z0-9_]+)/click/?$", public_views.click, name="click"),
    re_path(r"^(?P<slug>[-a-zA-Z0-9_]+)/contact/?$", public_views.contact, name="contact"),
    re_path(r"^(?P<slug>[-a-zA-Z0-9_]+)/subscribe/?$", public_views.subscribe, name="subscribe"),
    re_path(r"^(?P<slug>[-a-zA-Z0-9_]+)/post/(?P<platform_post_id>[0-9a-f-]{36})/?$", public_views.post, name="post"),
]
