"""The team's blog screens, under ``/staff/blog/``. Access is enforced in the views (``staff_required``)."""

from django.urls import path

from . import staff_views

app_name = "blog_staff"

urlpatterns = [
    path("", staff_views.articles, name="articles"),
    path("new/", staff_views.article_edit, name="article_new"),
    path("preview/", staff_views.preview, name="preview"),
    path("<int:article_id>/", staff_views.article_edit, name="article"),
    path("<int:article_id>/delete/", staff_views.article_delete, name="article_delete"),
    path("<int:article_id>/images/", staff_views.image_upload, name="image_upload"),
    path("<int:article_id>/images/<int:image_id>/delete/", staff_views.image_delete, name="image_delete"),
]
