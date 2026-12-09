"""Make again the thumbnails of the images that may be transparent.

A thumbnail carries the colour shown behind a transparent image
(``services.THUMBNAIL_MATTE``); run this once after that colour changes, so the
thumbnails already made follow it.

Usage:
    python manage.py rebuild_transparent_thumbnails
"""

from django.core.management.base import BaseCommand

from apps.media_library.services import rebuild_transparent_thumbnails


class Command(BaseCommand):
    help = "Rebuild the thumbnails of PNG, WebP and GIF images over the current matte colour."

    def handle(self, *args, **options):
        done, failed = rebuild_transparent_thumbnails()
        self.stdout.write(f"Rebuilt {done} thumbnail(s); {failed} could not be rebuilt.")
