"""What the site puts in an article page's ``<head>``, and the blog as a language model reads it.

The API hands these over ready to print, so the site decides nothing about
SEO: the team's choices on the article win, and whatever was left empty falls
back to the article's own title, short description and cover.
"""

from __future__ import annotations

from django.conf import settings

from . import services
from .models import Article

LOCALE = "pt_BR"
LANGUAGE = "pt-BR"

#: The most articles ``llms-full.txt`` carries, newest first.
LLMS_FULL_LIMIT = 30
LLMS_INDEX_LIMIT = 200


def article_url(article: Article) -> str:
    """Where the site shows the article."""
    return f"{settings.BLOG_SITE_URL}/{article.slug}/"


def canonical_url(article: Article) -> str:
    return article.canonical_url or article_url(article)


def _image(article: Article) -> dict | None:
    picture = article.social_image or article.cover
    if not picture:
        return None
    return {"url": services.absolute_url(picture.url), "alt": article.cover_alt or article.title}


def _keywords(article: Article) -> list[str]:
    words = [article.focus_keyword] if article.focus_keyword else []
    return words + [tag.name for tag in article.tags.all() if tag.name.lower() != article.focus_keyword.lower()]


def head(article: Article) -> dict:
    """Everything of the article's page ``<head>``: the tags, the link previews and the structured data."""
    published = article.published_at
    assert published is not None, "only an article the site shows has a head"
    modified = max(article.updated_at, published)
    title = article.seo_title or article.title
    description = article.seo_description or article.excerpt
    url = canonical_url(article)
    image = _image(article)
    keywords = _keywords(article)
    author = article.author.name.strip() if article.author and article.author.name.strip() else ""
    section = article.category.name if article.category else None
    site_name = settings.BLOG_SITE_NAME
    publisher = {"@type": "Organization", "name": site_name, "url": _site_root()}
    json_ld = {
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "headline": article.title[:110],
        "description": description,
        "url": url,
        "mainEntityOfPage": {"@type": "WebPage", "@id": url},
        "datePublished": published.isoformat(),
        "dateModified": modified.isoformat(),
        "inLanguage": LANGUAGE,
        "author": {"@type": "Person", "name": author} if author else publisher,
        "publisher": publisher,
        "wordCount": len(article.content_markdown.split()),
    }
    if image:
        json_ld["image"] = [image["url"]]
    if section:
        json_ld["articleSection"] = section
    if keywords:
        json_ld["keywords"] = ", ".join(keywords)
    breadcrumbs = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": site_name, "item": _site_root()},
            {"@type": "ListItem", "position": 2, "name": "Blog", "item": f"{settings.BLOG_SITE_URL}/"},
            {"@type": "ListItem", "position": 3, "name": article.title, "item": url},
        ],
    }
    return {
        "title": title,
        "description": description,
        "canonical_url": url,
        "robots": "noindex, nofollow" if article.noindex else "index, follow, max-image-preview:large",
        "keywords": keywords,
        "image": image,
        "open_graph": {
            "type": "article",
            "title": title,
            "description": description,
            "url": url,
            "site_name": site_name,
            "locale": LOCALE,
            "image": image,
            "published_time": published,
            "modified_time": modified,
            "author": author or None,
            "section": section,
            "tags": [tag.name for tag in article.tags.all()],
        },
        "twitter": {
            "card": "summary_large_image" if image else "summary",
            "title": title,
            "description": description,
            "image": image,
        },
        "json_ld": [json_ld, breadcrumbs],
    }


def _site_root() -> str:
    """The site's own address: the blog's, without its path."""
    scheme, _, rest = settings.BLOG_SITE_URL.partition("://")
    return f"{scheme}://{rest.split('/')[0]}/"


def _indexable():
    return services.listed(services.published().filter(noindex=False)).order_by("-published_at", "-id")


def llms_index() -> str:
    """The blog as an ``llms.txt`` section: a list of ``- [title](address): description``.

    Starts at an H2 so the site can append it to its own llms.txt as it is.
    """
    lines = ["## Blog", ""]
    lines += [
        f"- [{article.title}]({article_url(article)}): {article.seo_description or article.excerpt}"
        for article in _indexable()[:LLMS_INDEX_LIMIT]
    ]
    return "\n".join(lines) + "\n"


def llms_full() -> str:
    """The newest articles in full, as Markdown: what ``llms-full.txt`` is for."""
    parts = [f"# {settings.BLOG_SITE_NAME}: Blog", ""]
    for article in _indexable()[:LLMS_FULL_LIMIT]:
        facts = [f"Endereço: {article_url(article)}", f"Publicado em: {article.published_at:%Y-%m-%d}"]
        if article.category:
            facts.append(f"Categoria: {article.category.name}")
        if article.author and article.author.name.strip():
            facts.append(f"Autor: {article.author.name.strip()}")
        parts += [
            f"## {article.title}",
            "",
            *[f"- {fact}" for fact in facts],
            "",
            f"> {article.excerpt}",
            "",
            services.content_for_readers(article),
            "",
            "---",
            "",
        ]
    return "\n".join(parts)
