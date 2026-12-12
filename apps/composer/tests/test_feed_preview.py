"""The shape the composer's preview gives a post's media (composer.templatetags.feed_preview):
the frame of one photo or video per network, and how each network lays several out."""

from types import SimpleNamespace

import pytest
from django.template import Context, Template
from django.template.loader import render_to_string
from django.utils import translation

from apps.composer.templatetags.feed_preview import feed_frame, feed_grid, feed_strip, feed_width

PORTRAIT_4_5 = (1080, 1350)
PORTRAIT_3_4 = (1080, 1440)
UPRIGHT_9_16 = (1080, 1920)
SQUARE = (1080, 1080)
WIDE_16_9 = (1920, 1080)
PANORAMA = (3000, 800)


def _media(size, video=False):
    """A media item as the preview views build it (composer.views._preview_media_item)."""
    return {"url": "/media/x", "is_video": video, "ratio": round(size[0] / size[1], 2) if size else None}


@pytest.mark.parametrize(
    ("sizes", "layout", "more"),
    [
        ([WIDE_16_9, WIDE_16_9], "facebook-2-landscape", 0),
        ([PORTRAIT_3_4, PORTRAIT_3_4], "facebook-2-portrait", 0),
        ([PORTRAIT_4_5, PORTRAIT_4_5], "facebook-2-square", 0),
        ([SQUARE, SQUARE], "facebook-2-square", 0),
        ([WIDE_16_9, SQUARE, PORTRAIT_4_5], "facebook-3-landscape", 0),
        ([PORTRAIT_4_5, PORTRAIT_4_5, PORTRAIT_4_5], "facebook-3-portrait", 0),
        ([SQUARE, PORTRAIT_4_5, WIDE_16_9], "facebook-3-square", 0),
        ([WIDE_16_9, SQUARE, SQUARE, SQUARE], "facebook-4-landscape", 0),
        ([PORTRAIT_4_5] * 4, "facebook-4-portrait", 0),
        ([SQUARE] * 4, "facebook-4-square", 0),
        ([PORTRAIT_4_5] * 5, "facebook-5-square", 0),
        ([PORTRAIT_4_5] * 7, "facebook-5-square", 2),
        ([SQUARE] * 6, "facebook-5-square", 1),
        ([WIDE_16_9] * 7, "facebook-5-landscape", 2),
    ],
)
def test_facebook_tiles_follow_the_count_and_the_first_photos_shape(sizes, layout, more):
    """Measured on real posts: the first photo, wide, upright or square, picks the arrangement,
    five tiles are shown at most and the rest are counted on the last one."""
    grid = feed_grid([_media(size) for size in sizes], "facebook")

    assert grid["layout"] == layout
    assert len(grid["tiles"]) == min(len(sizes), 5)
    assert grid["more"] == more


def test_facebook_tiles_take_only_the_first_photos_shape_into_account():
    grid = feed_grid([_media(PORTRAIT_4_5), _media(WIDE_16_9), _media(SQUARE)], "facebook")

    assert grid["layout"] == "facebook-3-portrait"


def test_a_first_photo_of_unknown_size_is_tiled_as_a_square_one():
    grid = feed_grid([_media(None), _media(WIDE_16_9), _media(WIDE_16_9), _media(SQUARE)], "facebook")

    assert grid["layout"] == "facebook-4-square"


@pytest.mark.parametrize("platform", ["bluesky", "mastodon", "x"])
def test_the_networks_of_four_photos_tile_by_count_and_show_no_more_than_four(platform):
    """Their arrangement does not look at the photos' shapes, and a fifth photo is not
    published, so it is neither shown nor counted."""
    photos = [_media(PORTRAIT_4_5), _media(WIDE_16_9), _media(SQUARE), _media(SQUARE), _media(SQUARE)]

    assert feed_grid(photos[:2], platform)["layout"] == f"{platform}-2"
    assert feed_grid(photos[:3], platform)["layout"] == f"{platform}-3"
    grid = feed_grid(photos, platform)
    assert grid["layout"] == f"{platform}-4"
    assert len(grid["tiles"]) == 4
    assert grid["more"] == 0


@pytest.mark.parametrize(
    "platform", ["linkedin_personal", "linkedin_company", "pinterest", "google_business", "instagram", "threads"]
)
def test_a_network_that_does_not_tile_has_no_grid(platform):
    """LinkedIn, Pinterest and Google publish one photo; Instagram and Threads swipe."""
    assert feed_grid([_media(SQUARE)] * 3, platform) is None


def test_one_photo_is_not_a_grid():
    assert feed_grid([_media(SQUARE)], "facebook") is None
    assert feed_grid([], "facebook") is None


@pytest.mark.parametrize("platform", ["facebook", "bluesky"])
def test_a_post_led_by_a_video_is_that_video_alone_where_nothing_else_goes_out(platform):
    """The provider publishes the first video and drops the rest: tiles would show a post
    that never exists."""
    assert feed_grid([_media(WIDE_16_9, video=True), _media(SQUARE)], platform) is None


def test_threads_swipes_several_photos_in_one_row_each_tile_between_3_4_and_4_3():
    strip = feed_strip([_media(UPRIGHT_9_16), _media(SQUARE), _media(WIDE_16_9)], "threads")

    assert [tile["ratio"] for tile in strip] == ["0.75", "1", "1.3333"]
    # Every tile as tall as the row (0.517 of the column): its width is that times its shape.
    assert [tile["width"] for tile in strip] == ["38.775", "51.7", "68.9333"]
    assert strip[0]["item"]["ratio"] == 0.56


def test_a_threads_row_of_wide_photos_only_is_lower():
    strip = feed_strip([_media(WIDE_16_9)] * 3, "threads")

    assert {tile["width"] for tile in strip} == {"45.3333"}


def test_only_several_photos_on_threads_make_a_row():
    assert feed_strip([_media(SQUARE)], "threads") == []
    assert feed_strip([_media(SQUARE)] * 3, "facebook") == []
    assert feed_strip([_media(SQUARE)] * 5, "bluesky") == []


@pytest.mark.parametrize(
    ("platform", "size", "video", "frame"),
    [
        # Instagram shows what it accepts, 4:5 to 1.91:1, and cuts the rest to the nearest end.
        ("instagram", PORTRAIT_4_5, False, "0.8"),
        ("instagram", SQUARE, False, "1"),
        ("instagram", WIDE_16_9, False, "1.78"),
        ("instagram", UPRIGHT_9_16, False, "0.8"),
        ("instagram", PANORAMA, False, "1.91"),
        ("instagram_login", PORTRAIT_3_4, False, "0.8"),
        # Facebook shows one photo whole, upright up to 2:3.
        ("facebook", PORTRAIT_4_5, False, "0.8"),
        ("facebook", WIDE_16_9, False, "1.78"),
        ("facebook", UPRIGHT_9_16, False, "0.6667"),
        # A square or upright video sits in a square on Facebook; a wide one keeps its shape.
        ("facebook", UPRIGHT_9_16, True, "1"),
        ("facebook", PORTRAIT_4_5, True, "1"),
        ("facebook", WIDE_16_9, True, "1.78"),
        # LinkedIn and Pinterest show a photo whole; a LinkedIn video no taller than 4:5.
        ("linkedin_company", UPRIGHT_9_16, False, "0.56"),
        ("linkedin_personal", PANORAMA, False, "3.75"),
        ("linkedin_company", UPRIGHT_9_16, True, "0.8"),
        ("pinterest", UPRIGHT_9_16, False, "0.56"),
        # Bluesky cuts a photo only beyond 1:2; X between a square and 2:1.
        ("bluesky", UPRIGHT_9_16, False, "0.56"),
        ("bluesky", (800, 2400), False, "0.5"),
        ("x", PORTRAIT_4_5, False, "1"),
        ("x", PANORAMA, False, "2"),
        # A Google update's card is 4:3 whatever the photo.
        ("google_business", PORTRAIT_4_5, False, "1.3333"),
        ("google_business", WIDE_16_9, False, "1.3333"),
    ],
)
def test_one_media_is_framed_as_the_networks_feed_frames_it(platform, size, video, frame):
    assert feed_frame(_media(size, video=video), platform) == frame


@pytest.mark.parametrize(
    ("platform", "size", "width"),
    [
        # Threads, Bluesky and Mastodon cap the height: an upright photo is shown whole, narrower.
        ("threads", PORTRAIT_4_5, "63.44"),
        ("threads", WIDE_16_9, "100"),
        ("bluesky", PORTRAIT_4_5, "80"),
        ("bluesky", (800, 2400), "50"),
        ("mastodon", PORTRAIT_4_5, "87.44"),
        ("mastodon", SQUARE, "100"),
        # The others give every photo the whole column.
        ("facebook", UPRIGHT_9_16, "100"),
        ("instagram", PORTRAIT_4_5, "100"),
    ],
)
def test_an_upright_media_is_narrower_than_the_column_where_the_feed_caps_its_height(platform, size, width):
    assert feed_width(_media(size), platform) == width


def test_media_of_unknown_size_has_no_frame_so_the_template_falls_back():
    assert feed_frame(_media(None), "instagram") == ""
    assert feed_frame(None, "facebook") == ""
    assert feed_width(_media(None), "threads") == ""


def test_the_frame_is_written_for_css_whatever_the_pages_language():
    """Portuguese writes 0,8: a comma in ``aspect-ratio`` drops the whole declaration."""
    template = Template(
        '{% load feed_preview %}<i style="aspect-ratio: {{ m|feed_frame:"instagram"|default:"1" }};"></i>'
    )
    with translation.override("pt-br"):
        html = template.render(Context({"m": _media(PORTRAIT_4_5)}))

    assert 'style="aspect-ratio: 0.8;"' in html


def _card(platform, sizes):
    """The preview card of ``platform`` for a post with one photo per size, each at /media/<n>."""
    account = SimpleNamespace(platform=platform, account_name="Brand", account_handle="@brand", avatar_url="")
    slide = {"account": account, "title": "", "caption": "Hi", "truncated_caption": "Hi", "first_comment": ""}
    media = [{**_media(size), "url": f"/media/{n}"} for n, size in enumerate(sizes)]
    return render_to_string("composer/partials/_preview_post.html", {"p": slide, "media_items": media})


@pytest.mark.parametrize(
    ("platform", "layout", "shown"),
    [
        ("facebook", "feed-grid--facebook-5-square", 5),
        ("bluesky", "feed-grid--bluesky-4", 4),
        ("mastodon", "feed-grid--mastodon-4", 4),
        ("x", "feed-grid--x-4", 4),
    ],
)
def test_the_card_tiles_several_photos_as_the_network_does(platform, layout, shown):
    html = _card(platform, [PORTRAIT_4_5] * 7)

    assert layout in html
    assert [f'"/media/{n}"' in html for n in range(7)] == [n < shown for n in range(7)]
    assert ("+2" in html) is (platform == "facebook")


def test_the_threads_card_swipes_every_photo_in_one_row():
    html = _card("threads", [PORTRAIT_4_5, SQUARE, WIDE_16_9])

    assert html.count('class="feed-strip__tile"') == 3
    assert 'style="width: 41.36%; aspect-ratio: 0.8;"' in html


@pytest.mark.parametrize("platform", ["linkedin_company", "linkedin_personal", "pinterest", "google_business"])
def test_the_card_shows_the_first_photo_alone_where_only_it_is_published(platform):
    html = _card(platform, [PORTRAIT_4_5, SQUARE, WIDE_16_9])

    assert '"/media/0"' in html
    assert '"/media/1"' not in html
    assert '"/media/2"' not in html
    assert "feed-grid" not in html


def test_an_upright_photo_is_narrower_and_whole_in_the_threads_card():
    assert 'style="width: 63.44%; aspect-ratio: 0.8;"' in _card("threads", [PORTRAIT_4_5])
