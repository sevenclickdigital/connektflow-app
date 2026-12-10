"""The blog's rules: what the site may read, and how an article is written and removed."""

from __future__ import annotations

import math
import re
import zoneinfo

from django.conf import settings
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.utils import timezone
from django.utils.text import slugify

from apps.common.rich_text import render_markdown

from .models import Article, Category, Tag

#: Words of the API's own paths, which an article's address cannot take.
RESERVED_SLUGS = frozenset({"latest", "search"})

#: The dictionary PostgreSQL reads the articles and the search words with.
SEARCH_LANGUAGE = "portuguese"

#: The clock the team reads and writes publication dates on: the team's screens
#: have no brand, so no timezone of their own.
EDITORIAL_TIME_ZONE = zoneinfo.ZoneInfo("America/Sao_Paulo")

#: The shortest search worth running.
SEARCH_MIN_LENGTH = 2
SEARCH_MAX_LENGTH = 100

_WORDS_PER_MINUTE = 200
_MEDIA_PATH = re.compile(r"\]\((/[^/)][^)\s]*)")
_MEDIA_SRC = re.compile(r'(<img[^>]*\ssrc=")(/[^/"][^"]*)"')


def published() -> QuerySet[Article]:
    """The articles the site shows: published, and with their date already reached."""
    return Article.objects.filter(status=Article.Status.PUBLISHED, published_at__lte=timezone.now())


def listed(queryset: QuerySet[Article]) -> QuerySet[Article]:
    """``queryset`` with what a list of articles reads from other tables."""
    return queryset.select_related("author", "category").prefetch_related("tags")


def filtered(queryset: QuerySet[Article], *, category: str = "", tag: str = "") -> QuerySet[Article]:
    """``queryset`` narrowed to a category and a tag, each given by its slug."""
    if category:
        queryset = queryset.filter(category__slug=category)
    if tag:
        queryset = queryset.filter(tags__slug=tag)
    return queryset


def search(queryset: QuerySet[Article], text: str) -> QuerySet[Article]:
    """The articles of ``queryset`` about ``text``, the closest first.

    Whole words are matched in the title, the short description and the text
    (PostgreSQL full-text search, Portuguese), and a title that merely
    contains what was typed counts too, so a word still being typed finds
    something.
    """
    text = " ".join(text.split())[:SEARCH_MAX_LENGTH]
    if len(text) < SEARCH_MIN_LENGTH:
        return queryset.none()
    vector = (
        SearchVector("title", weight="A", config=SEARCH_LANGUAGE)
        + SearchVector("excerpt", weight="B", config=SEARCH_LANGUAGE)
        + SearchVector("content_markdown", weight="C", config=SEARCH_LANGUAGE)
    )
    query = SearchQuery(text, config=SEARCH_LANGUAGE, search_type="websearch")
    return (
        queryset.annotate(search=vector, rank=SearchRank(vector, query))
        .filter(Q(search=query) | Q(title__icontains=text))
        .order_by("-rank", "-published_at", "-id")
    )


def categories_in_use() -> QuerySet[Category]:
    """The categories with an article the site shows, and how many each has."""
    return _in_use(Category)


def tags_in_use() -> QuerySet[Tag]:
    """The tags with an article the site shows, and how many each has."""
    return _in_use(Tag)


def _in_use(model):
    shown = Q(articles__status=Article.Status.PUBLISHED, articles__published_at__lte=timezone.now())
    return (
        model.objects.annotate(article_count=Count("articles", filter=shown))
        .filter(article_count__gt=0)
        .order_by("name")
    )


def absolute_url(path: str) -> str:
    """``path`` of this app as an address another site can load."""
    if not path or "://" in path:
        return path
    return f"{settings.APP_URL.rstrip('/')}{path}"


def content_html(article: Article) -> str:
    """The article's text as HTML for another site: its pictures carry this app's address."""
    html = render_markdown(article.content_markdown, images=True)
    return _MEDIA_SRC.sub(lambda match: f'{match[1]}{absolute_url(match[2])}"', html)


def content_for_readers(article: Article) -> str:
    """The article's Markdown for a reader outside this app: its pictures carry this app's address."""
    return _MEDIA_PATH.sub(lambda match: f"]({absolute_url(match[1])}", article.content_markdown).strip()


def reading_minutes(article: Article) -> int:
    return max(1, math.ceil(len(article.content_markdown.split()) / _WORDS_PER_MINUTE))


def unique_slug(model, text: str, *, instance=None, max_length: int) -> str:
    """A slug of ``text`` no other row of ``model`` has; empty when ``text`` has no letter or digit."""
    base = slugify(text)[:max_length].strip("-")
    if not base:
        return ""
    others = model.objects.exclude(pk=instance.pk) if instance is not None and instance.pk else model.objects.all()
    slug, number = base, 2
    while slug in RESERVED_SLUGS or others.filter(slug=slug).exists():
        suffix = f"-{number}"
        slug = f"{base[: max_length - len(suffix)]}{suffix}"
        number += 1
    return slug


def category_named(name: str) -> Category | None:
    """The category called ``name``, created when there is none; ``None`` for an empty name."""
    name = " ".join(name.split())[:80]
    if not name:
        return None
    existing = Category.objects.filter(name__iexact=name).first()
    if existing:
        return existing
    slug = unique_slug(Category, name, max_length=90)
    return Category.objects.create(name=name, slug=slug) if slug else None


def set_tags(article: Article, names: str) -> None:
    """Make ``article`` carry exactly the tags of ``names`` (separated by commas)."""
    tags: list[Tag] = []
    for raw in names.split(","):
        name = " ".join(raw.split())[:50]
        if not name or any(tag.name.lower() == name.lower() for tag in tags):
            continue
        tag = Tag.objects.filter(name__iexact=name).first()
        if tag is None:
            slug = unique_slug(Tag, name, max_length=60)
            if not slug:
                continue
            tag = Tag.objects.create(name=name, slug=slug)
        tags.append(tag)
    article.tags.set(tags)


def drop_unused_labels() -> None:
    """Remove the categories and tags no article carries any more."""
    Category.objects.filter(articles__isnull=True).delete()
    Tag.objects.filter(articles__isnull=True).delete()


def delete_image(image) -> None:
    stored = image.image
    image.delete()
    transaction.on_commit(lambda: stored.delete(save=False))


@transaction.atomic
def delete_article(article: Article) -> None:
    """Remove the article with its cover and the pictures of its text."""
    files = [image.image for image in article.images.all()]
    files += [stored for stored in (article.cover, article.social_image) if stored]
    article.delete()
    drop_unused_labels()
    transaction.on_commit(lambda: [stored.delete(save=False) for stored in files])
