"""The blog's public API: what the site may read, a page at a time."""

from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.blog import api, services
from apps.blog.models import Article, Category, Tag

BASE = "/api/blog/v1"


@pytest.fixture(autouse=True)
def _app_address(settings):
    settings.APP_URL = "https://app.example"
    cache.clear()


def _article(title, *, days_ago=1, status=Article.Status.PUBLISHED, **fields):
    return Article.objects.create(
        title=title,
        slug=services.unique_slug(Article, title, max_length=220),
        excerpt=fields.pop("excerpt", "Short"),
        content_markdown=fields.pop("content_markdown", "Text"),
        status=status,
        published_at=timezone.now() - timedelta(days=days_ago),
        **fields,
    )


def _slugs(response):
    return [row["slug"] for row in response.json()["results"]]


@pytest.mark.django_db
def test_the_list_shows_only_what_is_published_and_due(client):
    _article("Old one", days_ago=5)
    _article("New one", days_ago=1)
    _article("A draft", status=Article.Status.DRAFT)
    _article("Scheduled", days_ago=-2)

    response = client.get(f"{BASE}/posts/")

    assert response.status_code == 200
    assert _slugs(response) == ["new-one", "old-one"]
    assert response.json()["count"] == 2
    assert response["Access-Control-Allow-Origin"] == "*"


@pytest.mark.django_db
def test_a_draft_and_a_scheduled_article_cannot_be_opened(client):
    _article("A draft", status=Article.Status.DRAFT)
    _article("Scheduled", days_ago=-2)

    missing = client.get(f"{BASE}/posts/a-draft/")
    assert missing.status_code == 404
    assert missing["Access-Control-Allow-Origin"] == "*"
    assert client.get(f"{BASE}/posts/scheduled/").status_code == 404


@pytest.mark.django_db
def test_the_list_comes_a_page_at_a_time_and_never_more_than_the_cap(client):
    for number in range(api.PAGE_SIZE_MAX + 5):
        _article(f"Article {number}", days_ago=number + 1)

    first = client.get(f"{BASE}/posts/?page_size=2").json()
    assert (first["count"], first["pages"], first["next_page"], first["previous_page"]) == (55, 28, 2, None)
    assert [row["slug"] for row in first["results"]] == ["article-0", "article-1"]

    second = client.get(f"{BASE}/posts/?page_size=2&page=2").json()
    assert [row["slug"] for row in second["results"]] == ["article-2", "article-3"]
    assert second["previous_page"] == 1

    greedy = client.get(f"{BASE}/posts/?page_size=100000").json()
    assert greedy["page_size"] == api.PAGE_SIZE_MAX
    assert len(greedy["results"]) == api.PAGE_SIZE_MAX

    assert client.get(f"{BASE}/posts/?page=999").json()["results"] == []


@pytest.mark.django_db
def test_the_list_narrows_to_a_category_and_a_tag(client):
    tips = Category.objects.create(name="Tips", slug="tips")
    reels = Tag.objects.create(name="Reels", slug="reels")
    _article("With both", category=tips).tags.add(reels)
    _article("Only category", category=tips)
    _article("Neither")

    assert set(_slugs(client.get(f"{BASE}/posts/?category=tips"))) == {"with-both", "only-category"}
    assert _slugs(client.get(f"{BASE}/posts/?category=tips&tag=reels")) == ["with-both"]


@pytest.mark.django_db
def test_the_latest_are_bounded_and_can_leave_one_out(client):
    for number in range(api.LATEST_MAX + 3):
        _article(f"Article {number}", days_ago=number + 1)

    assert _slugs(client.get(f"{BASE}/posts/latest/")) == ["article-0", "article-1", "article-2"]
    assert _slugs(client.get(f"{BASE}/posts/latest/?limit=2&exclude=article-0")) == ["article-1", "article-2"]
    assert len(_slugs(client.get(f"{BASE}/posts/latest/?limit=500"))) == api.LATEST_MAX


@pytest.mark.django_db
def test_the_search_reads_title_description_and_text(client):
    _article("Como agendar publicações", excerpt="Calendário")
    _article("Outra coisa", excerpt="Sobre agendamento de conteúdo")
    _article("Terceiro", content_markdown="Dicas para **agendar** stories")
    _article("Sem relação")
    _article("Agendar rascunho", status=Article.Status.DRAFT)

    found = client.get(f"{BASE}/posts/search/?q=agendar").json()

    assert {row["slug"] for row in found["results"]} == {"como-agendar-publicacoes", "outra-coisa", "terceiro"}
    assert found["results"][0]["slug"] == "como-agendar-publicacoes"
    assert client.get(f"{BASE}/posts/search/?q=agendar+publi").json()["count"] == 1
    assert client.get(f"{BASE}/posts/search/?q=a").json()["count"] == 0
    assert client.get(f"{BASE}/posts/search/").json()["count"] == 0


@pytest.mark.django_db
def test_an_article_carries_its_text_and_metadata_and_nothing_private(client, user):
    user.name = "Ana Lima"
    user.save()
    category = Category.objects.create(name="Tips", slug="tips")
    article = _article(
        "Full one",
        author=user,
        category=category,
        cover="blog/covers/c.webp",
        cover_alt="A cover",
        content_markdown="Hello\n\n![Chart](/media/blog/images/x.png)\n\n<script>alert(1)</script>",
    )
    article.tags.add(Tag.objects.create(name="Reels", slug="reels"))

    body = client.get(f"{BASE}/posts/full-one/").json()

    assert body["author"] == {"name": "Ana Lima", "avatar_url": None}
    assert body["category"] == {"name": "Tips", "slug": "tips"}
    assert body["tags"] == [{"name": "Reels", "slug": "reels"}]
    assert body["cover"] == {"url": "https://app.example/media/blog/covers/c.webp", "alt": "A cover"}
    assert 'src="https://app.example/media/blog/images/x.png"' in body["content_html"]
    assert "<script" not in body["content_html"]
    assert user.email not in str(body)


@pytest.mark.django_db
def test_an_author_without_a_name_does_not_show_the_e_mail(client, user):
    user.name = ""
    user.save()
    _article("Unnamed", author=user)

    body = client.get(f"{BASE}/posts/unnamed/").json()

    assert user.email.split("@")[0] not in body["author"]["name"]


@pytest.mark.django_db
def test_categories_and_tags_count_only_what_the_site_shows(client):
    tips = Category.objects.create(name="Tips", slug="tips")
    Category.objects.create(name="Empty", slug="empty")
    hidden = Tag.objects.create(name="Hidden", slug="hidden")
    _article("Shown", category=tips)
    _article("A draft", category=tips, status=Article.Status.DRAFT).tags.add(hidden)

    assert client.get(f"{BASE}/categories/").json() == [{"name": "Tips", "slug": "tips", "article_count": 1}]
    assert client.get(f"{BASE}/tags/").json() == []


@pytest.mark.django_db
def test_an_address_that_calls_too_often_is_told_to_wait(client, settings, monkeypatch):
    settings.RATELIMIT_ENABLE = True
    monkeypatch.setattr(api, "RATE", "2/m")

    assert client.get(f"{BASE}/posts/").status_code == 200
    assert client.get(f"{BASE}/tags/").status_code == 200
    refused = client.get(f"{BASE}/posts/")

    assert refused.status_code == 429
    assert refused["Retry-After"] == "60"


@pytest.mark.django_db
def test_the_api_only_reads(client):
    assert client.post(f"{BASE}/posts/", {}).status_code == 405


@pytest.mark.django_db
def test_an_article_brings_its_page_head_ready(client, user, settings):
    settings.BLOG_SITE_URL = "https://site.example/blog"
    user.name = "Ana Lima"
    user.save()
    article = _article(
        "Plain title",
        excerpt="Plain description",
        author=user,
        category=Category.objects.create(name="Tips", slug="tips"),
        cover="blog/covers/c.webp",
    )
    article.tags.add(Tag.objects.create(name="Reels", slug="reels"))

    body = client.get(f"{BASE}/posts/plain-title/").json()
    head = body["seo"]

    assert body["url"] == head["canonical_url"] == "https://site.example/blog/plain-title/"
    assert (head["title"], head["description"]) == ("Plain title", "Plain description")
    assert head["robots"].startswith("index, follow")
    assert head["image"] == {"url": "https://app.example/media/blog/covers/c.webp", "alt": "Plain title"}
    assert head["open_graph"]["type"] == "article"
    assert head["open_graph"]["section"] == "Tips"
    assert head["twitter"]["card"] == "summary_large_image"
    posting, breadcrumbs = head["json_ld"]
    assert posting["@type"] == "BlogPosting"
    assert posting["author"] == {"@type": "Person", "name": "Ana Lima"}
    assert posting["image"] == ["https://app.example/media/blog/covers/c.webp"]
    assert breadcrumbs["itemListElement"][0]["item"] == "https://site.example/"


@pytest.mark.django_db
def test_what_the_team_wrote_for_search_engines_wins(client):
    _article(
        "Plain title",
        seo_title="Search title",
        seo_description="Search description",
        focus_keyword="scheduling",
        social_image="blog/social/s.webp",
        cover="blog/covers/c.webp",
        canonical_url="https://elsewhere.example/original/",
        noindex=True,
    )

    head = client.get(f"{BASE}/posts/plain-title/").json()["seo"]

    assert (head["title"], head["description"]) == ("Search title", "Search description")
    assert head["canonical_url"] == "https://elsewhere.example/original/"
    assert head["robots"] == "noindex, nofollow"
    assert head["keywords"] == ["scheduling"]
    assert head["image"]["url"].endswith("/media/blog/social/s.webp")
    assert head["json_ld"][0]["headline"] == "Plain title"


@pytest.mark.django_db
def test_the_blog_is_listed_for_language_models(client, settings):
    settings.BLOG_SITE_URL = "https://site.example/blog"
    _article("Shown", excerpt="About it", content_markdown="Body\n\n![Chart](/media/blog/images/x.png)")
    _article("Hidden from search", noindex=True)
    _article("A draft", status=Article.Status.DRAFT)

    index = client.get(f"{BASE}/llms.txt")
    full = client.get(f"{BASE}/llms-full.txt")

    assert index["Content-Type"].startswith("text/plain")
    assert index.content.decode() == "## Blog\n\n- [Shown](https://site.example/blog/shown/): About it\n"
    text = full.content.decode()
    assert "## Shown" in text
    assert "![Chart](https://app.example/media/blog/images/x.png)" in text
    assert "Hidden from search" not in text
    assert "A draft" not in text
