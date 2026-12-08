"""The whole URL map of the link-in-bio host (see ``BioHostMiddleware``)."""

from django.conf import settings
from django.urls import include, path
from django.views.generic import RedirectView

from apps.common import legal_views
from config.urls import media_urlpatterns

urlpatterns = [
    # The bare host has nothing of its own to show: it leads to the product.
    path("", RedirectView.as_view(url=settings.APP_URL)),
    path("robots.txt", legal_views.robots_txt),
    path("", include("apps.bio.public_urls")),
]

# A page's picture is stored with the app's media, and with local storage its
# address is relative: this host has to answer it too.
if settings.SERVE_MEDIA:
    urlpatterns += media_urlpatterns()

handler404 = "apps.bio.public_views.not_found"
