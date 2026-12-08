"""Routing of the host that serves nothing but the brands' link-in-bio pages."""

from django.conf import settings
from django.core.exceptions import DisallowedHost


class BioHostMiddleware:
    """On ``BIO_PAGE_HOST``, resolve addresses against ``apps.bio.host_urls`` only.

    The app's own routes (sign-in, workspaces, API) do not exist on that host,
    so a brand's address can never collide with one or stand in for it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        bio_host = settings.BIO_PAGE_HOST
        if bio_host:
            try:
                host = request.get_host().rsplit(":", 1)[0].lower()
            except DisallowedHost:
                host = ""
            if host == bio_host:
                request.urlconf = "apps.bio.host_urls"
        return self.get_response(request)
