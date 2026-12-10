"""The blog's public API, read by the site: ``/api/blog/v1/``.

Read-only and open: it returns only what the site publishes anyway (articles
that are published and whose date has come). No key, no session, and any
origin may call it from a browser. Every list is paged with a capped page
size, and a visitor's address has a budget of calls per minute, so no call
can ask the database for the whole blog at once.

OpenAPI docs render at ``/api/blog/v1/docs``.
"""

from __future__ import annotations

import functools
import math
from datetime import datetime

from allauth.account.adapter import get_adapter
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.cache import patch_cache_control
from django_ratelimit.core import is_ratelimited
from ninja import NinjaAPI, Query, Schema
from ninja.decorators import decorate_view

from . import seo, services
from .models import Article

#: Calls one address may make per minute. A full build of the site reads
#: every page of the list once, far below this.
RATE = "120/m"

PAGE_SIZE = 12
PAGE_SIZE_MAX = 50
LATEST_DEFAULT = 3
LATEST_MAX = 20

#: How long the site, a browser or a CDN may reuse an answer.
CACHE_SECONDS = 60

api = NinjaAPI(
    title="Connekt Flow Blog API",
    version="1.0.0",
    description=(
        "The articles of the Connekt Flow blog, for the public site. Read-only, no "
        "authentication. Lists are paged (`page`, `page_size` up to 50) and each address "
        "may make 120 calls per minute (HTTP 429 with `Retry-After` beyond that)."
    ),
    urls_namespace="blog_api_v1",
    auth=None,
)


class LabelOut(Schema):
    name: str
    slug: str


class LabelCountOut(LabelOut):
    article_count: int


class AuthorOut(Schema):
    name: str
    avatar_url: str | None


class CoverOut(Schema):
    url: str
    alt: str


class ArticleOut(Schema):
    slug: str
    title: str
    excerpt: str
    url: str
    cover: CoverOut | None
    published_at: datetime
    updated_at: datetime
    reading_minutes: int
    category: LabelOut | None
    tags: list[LabelOut]
    author: AuthorOut | None


class ImageOut(Schema):
    url: str
    alt: str


class OpenGraphOut(Schema):
    type: str
    title: str
    description: str
    url: str
    site_name: str
    locale: str
    image: ImageOut | None
    published_time: datetime
    modified_time: datetime
    author: str | None
    section: str | None
    tags: list[str]


class TwitterOut(Schema):
    card: str
    title: str
    description: str
    image: ImageOut | None


class SeoOut(Schema):
    """An article page's ``<head>``, ready to print."""

    title: str
    description: str
    canonical_url: str
    robots: str
    keywords: list[str]
    image: ImageOut | None
    open_graph: OpenGraphOut
    twitter: TwitterOut
    json_ld: list[dict]


class ArticleDetailOut(ArticleOut):
    content_html: str
    content_markdown: str
    seo: SeoOut


class ArticlePageOut(Schema):
    count: int
    page: int
    page_size: int
    pages: int
    next_page: int | None
    previous_page: int | None
    results: list[ArticleOut]


class ArticleListOut(Schema):
    results: list[ArticleOut]


class PageParams(Schema):
    page: int = 1
    page_size: int = PAGE_SIZE
    category: str = ""
    tag: str = ""


def _author(article: Article) -> dict | None:
    author = article.author
    if author is None:
        return None
    # ``display_name`` falls back to the start of the e-mail, which is not for the public.
    return {
        "name": author.name.strip() or "Connekt Flow",
        "avatar_url": services.absolute_url(author.avatar.url) if author.avatar else None,
    }


def _article(article: Article) -> dict:
    return {
        "slug": article.slug,
        "title": article.title,
        "url": seo.article_url(article),
        "excerpt": article.excerpt,
        "cover": {"url": services.absolute_url(article.cover.url), "alt": article.cover_alt} if article.cover else None,
        "published_at": article.published_at,
        "updated_at": article.updated_at,
        "reading_minutes": services.reading_minutes(article),
        "category": article.category,
        "tags": list(article.tags.all()),
        "author": _author(article),
    }


def _page(queryset, params: PageParams) -> dict:
    """One page of ``queryset``; a page past the end is empty, not an error."""
    page = max(params.page, 1)
    page_size = min(max(params.page_size, 1), PAGE_SIZE_MAX)
    count = queryset.count()
    pages = max(math.ceil(count / page_size), 1)
    start = (page - 1) * page_size
    return {
        "count": count,
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "next_page": page + 1 if page < pages else None,
        "previous_page": page - 1 if 1 < page <= pages + 1 else None,
        "results": [_article(article) for article in services.listed(queryset)[start : start + page_size]],
    }


def _open_read(view):
    """Hold the caller to ``RATE`` and mark the answer as public and reusable."""

    @functools.wraps(view)
    def wrapped(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        limited = is_ratelimited(
            request=request,
            group="blog_api",
            key=lambda _group, req: get_adapter().get_client_ip(req),
            rate=RATE,
            increment=True,
        )
        if limited:
            # Answered here: an exception raised outside the operation never reaches Ninja's handlers.
            response = JsonResponse({"detail": "Too many requests. Try again in a minute."}, status=429)
            response["Retry-After"] = "60"
            response["Access-Control-Allow-Origin"] = "*"
            return response
        try:
            response = view(request, *args, **kwargs)
        except Http404:
            # Answered here too, so a browser on another origin reads the 404 instead of a CORS failure.
            response = JsonResponse({"detail": "Not found."}, status=404)
        response["Access-Control-Allow-Origin"] = "*"
        patch_cache_control(response, public=True, max_age=CACHE_SECONDS)
        return response

    return wrapped


@api.get("/posts/", response=ArticlePageOut, summary="List the articles, newest first")
@decorate_view(_open_read)
def list_articles(request, params: Query[PageParams]):
    """Every published article, paged. `category` and `tag` take a slug."""
    queryset = services.filtered(services.published(), category=params.category, tag=params.tag)
    return _page(queryset.order_by("-published_at", "-id"), params)


@api.get("/posts/latest/", response=ArticleListOut, summary="The latest articles")
@decorate_view(_open_read)
def latest_articles(request, limit: int = LATEST_DEFAULT, category: str = "", tag: str = "", exclude: str = ""):
    """The `limit` newest articles (3 by default, 20 at most), optionally of one
    `category` or `tag` (slugs). `exclude` leaves one article out by its slug,
    for the "read next" block of an article's own page."""
    queryset = services.filtered(services.published(), category=category, tag=tag)
    if exclude:
        queryset = queryset.exclude(slug=exclude)
    limit = min(max(limit, 1), LATEST_MAX)
    newest = services.listed(queryset.order_by("-published_at", "-id"))[:limit]
    return {"results": [_article(article) for article in newest]}


@api.get("/posts/search/", response=ArticlePageOut, summary="Search the articles")
@decorate_view(_open_read)
def search_articles(request, params: Query[PageParams], q: str = ""):
    """The articles about `q` (2 to 100 characters), the closest first, paged.
    Looks in the title, the short description and the text. A shorter `q`
    gives an empty page."""
    queryset = services.filtered(services.published(), category=params.category, tag=params.tag)
    return _page(services.search(queryset, q), params)


@api.get("/posts/{slug}/", response=ArticleDetailOut, summary="One article, with its text")
@decorate_view(_open_read)
def get_article(request, slug: str):
    article = get_object_or_404(services.listed(services.published()), slug=slug)
    return {
        **_article(article),
        "content_html": services.content_html(article),
        "content_markdown": article.content_markdown,
        "seo": seo.head(article),
    }


@api.get("/categories/", response=list[LabelCountOut], summary="The categories in use")
@decorate_view(_open_read)
def list_categories(request):
    return list(services.categories_in_use())


@api.get("/tags/", response=list[LabelCountOut], summary="The tags in use")
@decorate_view(_open_read)
def list_tags(request):
    return list(services.tags_in_use())


def _text(body: str) -> HttpResponse:
    return HttpResponse(body, content_type="text/plain; charset=utf-8")


@api.get("/llms.txt", summary="The blog as an llms.txt section", response={200: str})
@decorate_view(_open_read)
def llms_index(request):
    """A Markdown list of the articles (title, address, description) under a
    `## Blog` heading, for the site to append to its own `llms.txt`. Plain text."""
    return _text(seo.llms_index())


@api.get("/llms-full.txt", summary="The newest articles in full, as Markdown", response={200: str})
@decorate_view(_open_read)
def llms_full(request):
    """The 30 newest articles with their whole text, for the site's
    `llms-full.txt`. Plain text."""
    return _text(seo.llms_full())
