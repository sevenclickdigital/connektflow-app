"""The shape each network's feed gives a post's media, for the composer's preview.

A preview that crops a photo the network will show whole, or the other way round, misleads
whoever is about to publish. The rules here were measured on the networks' own pages (desktop
web, signed out, December 2026: the tiles of real posts against their files' sizes) and are the
one place to change when a feed changes. What could not be measured says so where it is set.

A media item is the dict the preview views build (``composer.views._preview_media_item``): its
``ratio`` is width / height, or None when the file's size is not known yet. Sizes are in column
widths: the width of the post's media column is 1.
"""

from typing import NamedTuple

from django import template

register = template.Library()


class Frame(NamedTuple):
    """The frame a feed gives one photo or video. A shape (width / height) between ``tallest``
    and ``widest`` is shown whole; one outside is cropped to the nearest end. With
    ``max_height``, media that would stand taller than that gets narrower than the column
    instead of being cropped. None leaves a side open."""

    tallest: float | None = None
    widest: float | None = None
    max_height: float | None = None


# Networks left out show a photo whole at the column's width, whatever its shape (measured on
# Pinterest, from 1:3 to 3:2, and on LinkedIn's public pages, from 1:2 to 3:2).
PHOTO_FRAMES = {
    # What Instagram accepts, which the composer already asks for (compose.html ratioRule).
    "instagram": Frame(0.8, 1.91),
    "instagram_login": Frame(0.8, 1.91),
    "facebook": Frame(tallest=2 / 3),
    "threads": Frame(max_height=0.793),
    "bluesky": Frame(tallest=0.5, max_height=1.0),
    "mastodon": Frame(max_height=1.093),
    # Measured on X's own embed, the timeline being closed to a signed-out browser; it is the
    # range X documents for desktop (its phone app shows a photo upright up to 3:4).
    "x": Frame(1.0, 2.0),
    # Not measured: the 4:3 card the size guides give an update, which is also the shape
    # the app recommends for it (PlatformPost.FEED_RATIOS).
    "google_business": Frame(4 / 3, 4 / 3),
}

# One video, where its frame differs from a photo's. Facebook and LinkedIn fit the whole video
# inside a frame no taller than this, bars on the sides.
VIDEO_FRAMES = {
    "facebook": Frame(tallest=1.0),
    "linkedin_personal": Frame(tallest=0.8),
    "linkedin_company": Frame(tallest=0.8),
}

# Networks that lay several photos out as tiles, and how many tiles they show. Facebook counts
# the photos left over on its last tile; the others take no more than four. LinkedIn and
# Pinterest are not here: their providers publish the first photo alone.
GRID_TILES = {"facebook": 5, "bluesky": 4, "mastodon": 4, "x": 4}
COUNTS_THE_REST = {"facebook"}
# Led by a video, a post of these goes out as that video alone (their providers send nothing
# else of it), so there is nothing to tile.
VIDEO_GOES_ALONE = {"facebook", "bluesky"}

# From which shape of the first photo Facebook picks its upright or its wide layout. Measured:
# 4:5 and taller lead the upright ones, 5:4 and wider the wide ones, a square neither.
PORTRAIT_BELOW = 0.9
LANDSCAPE_ABOVE = 1.1
# Two photos stand side by side as tall halves only from 3:4 up; a 4:5 pair is two squares.
TALL_PAIR_UP_TO = 0.755


class Strip(NamedTuple):
    """A row of photos swiped sideways: its ``height``, and the tallest and widest shape of a
    tile (a photo outside is cropped)."""

    height: float
    tallest: float
    widest: float


# Threads puts every set of photos in one row.
THREADS_STRIP = Strip(height=0.517, tallest=0.75, widest=4 / 3)
# The lower row seen on every Threads set made only of wide photos (three to nine of them);
# what exactly makes Threads pick it was not found.
THREADS_WIDE_STRIP = Strip(height=0.34, tallest=0.75, widest=4 / 3)


def _css_number(value: float) -> str:
    """``value`` for a style attribute: a template would write a float in the page's language,
    and "0,8" is not CSS."""
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _clamp(ratio: float, tallest: float | None, widest: float | None) -> float:
    if tallest is not None and ratio < tallest:
        return tallest
    if widest is not None and ratio > widest:
        return widest
    return ratio


def _frame(item, platform: str) -> Frame:
    if (item or {}).get("is_video") and platform in VIDEO_FRAMES:
        return VIDEO_FRAMES[platform]
    return PHOTO_FRAMES.get(platform, Frame())


def frame_ratio(item, platform: str) -> float | None:
    """The shape (width / height) of the frame ``platform``'s feed gives ``item`` alone, or None
    when its size is unknown."""
    ratio = (item or {}).get("ratio")
    if not ratio:
        return None
    frame = _frame(item, platform)
    return _clamp(ratio, frame.tallest, frame.widest)


def frame_width(item, platform: str) -> float | None:
    """How much of the column's width that frame takes (1 is all of it), or None when the
    size is unknown."""
    ratio = frame_ratio(item, platform)
    if not ratio:
        return None
    max_height = _frame(item, platform).max_height
    return min(1.0, max_height * ratio) if max_height else 1.0


@register.filter
def feed_frame(item, platform):
    """The CSS ``aspect-ratio`` of the frame ``platform`` gives ``item``, "" when unknown (the
    template then falls back: ``|default:"auto"`` lets an image keep its own shape)."""
    ratio = frame_ratio(item, platform)
    return _css_number(ratio) if ratio else ""


@register.filter
def feed_width(item, platform):
    """That frame's width as a percentage of the column, "" when unknown."""
    width = frame_width(item, platform)
    return _css_number(width * 100) if width else ""


def _facebook_shape(item, count: int) -> str:
    ratio = (item or {}).get("ratio")
    if not ratio:
        return "square"
    if ratio > LANDSCAPE_ABOVE:
        return "landscape"
    if ratio < (TALL_PAIR_UP_TO if count == 2 else PORTRAIT_BELOW):
        # Five tiles are laid out the same for an upright and a square first photo.
        return "square" if count == GRID_TILES["facebook"] else "portrait"
    return "square"


@register.simple_tag
def feed_grid(media_items, platform):
    """How ``platform`` tiles a post's photos: ``{"layout", "tiles", "more"}``, or None when it
    shows one media alone (a network that does not tile, a single photo, a post led by a video
    where that video is all that goes out).

    ``layout`` names the arrangement, one ``.feed-grid--*`` class in compose.html per measured
    one: "<network>-<tiles>", and on Facebook "facebook-<tiles>-<landscape|portrait|square>",
    since there the first photo's shape picks it. ``tiles`` is the media shown and ``more`` how
    many are counted on the last tile.
    """
    items = list(media_items or [])
    limit = GRID_TILES.get(platform)
    if not limit or len(items) < 2:
        return None
    if items[0].get("is_video") and platform in VIDEO_GOES_ALONE:
        return None
    tiles = items[:limit]
    layout = f"{platform}-{len(tiles)}"
    if platform == "facebook":
        layout = f"{layout}-{_facebook_shape(tiles[0], len(tiles))}"
    return {
        "layout": layout,
        "tiles": tiles,
        "more": max(0, len(items) - limit) if platform in COUNTS_THE_REST else 0,
    }


@register.simple_tag
def feed_strip(media_items, platform):
    """The row ``platform`` swipes a post's photos in: a list of ``{"item", "ratio", "width"}``,
    the tile's CSS ``aspect-ratio`` and its width as a percentage of the column. Empty for a
    network that has no such row (all but Threads) and for a single photo."""
    items = list(media_items or [])
    if platform != "threads" or len(items) < 2:
        return []
    every_one_wide = all((item.get("ratio") or 1) > 1 for item in items)
    strip = THREADS_WIDE_STRIP if every_one_wide else THREADS_STRIP
    tiles = []
    for item in items:
        ratio = _clamp(item.get("ratio") or 1, strip.tallest, strip.widest)
        tiles.append({"item": item, "ratio": _css_number(ratio), "width": _css_number(strip.height * ratio * 100)})
    return tiles
