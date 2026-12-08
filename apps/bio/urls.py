from django.urls import path

from . import views

app_name = "bio"

urlpatterns = [
    path("", views.overview, name="overview"),
    path("edit/", views.editor, name="editor"),
    path("preview/", views.preview, name="preview"),
    path("save/", views.save, name="save"),
    path("avatar/", views.avatar, name="avatar"),
    path("blocks/", views.block_add, name="block_add"),
    path("blocks/order/", views.block_order, name="block_order"),
    path("blocks/<uuid:block_id>/", views.block_update, name="block_update"),
    path("blocks/<uuid:block_id>/delete/", views.block_delete, name="block_delete"),
    path("blocks/<uuid:block_id>/image/", views.block_image, name="block_image"),
    path("layout/", views.layout_apply, name="layout_apply"),
]
