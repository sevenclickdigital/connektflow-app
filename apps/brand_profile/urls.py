from django.urls import path

from . import views

app_name = "brand_profile"

urlpatterns = [
    path("", views.index, name="index"),
    path("cards/<slug:card>/", views.card_edit, name="card_edit"),
    path("mascot/", views.mascot_edit, name="mascot_edit"),
    path("items/<slug:kind>/", views.item_edit, name="item_add"),
    path("items/<slug:kind>/<uuid:item_id>/", views.item_edit, name="item_edit"),
    path("items/<slug:kind>/<uuid:item_id>/delete/", views.item_delete, name="item_delete"),
    path("pillars/", views.pillars, name="pillars"),
    path("offers/<uuid:item_id>/move/<slug:direction>/", views.offer_move, name="offer_move"),
    path("offers/<uuid:item_id>/duplicate/", views.offer_duplicate, name="offer_duplicate"),
    path("personas/<uuid:item_id>/photo/", views.persona_photo, name="persona_photo"),
    path("images/<slug:role>/", views.asset_add, name="asset_add"),
    path("images/<uuid:link_id>/remove/", views.asset_remove, name="asset_remove"),
    path("suggestions/<uuid:suggestion_id>/", views.suggestion_review, name="suggestion_review"),
    path("suggestions/<uuid:suggestion_id>/accept/", views.suggestion_accept, name="suggestion_accept"),
    path("suggestions/<uuid:suggestion_id>/dismiss/", views.suggestion_dismiss, name="suggestion_dismiss"),
    path("reviewed/", views.mark_reviewed, name="mark_reviewed"),
]
