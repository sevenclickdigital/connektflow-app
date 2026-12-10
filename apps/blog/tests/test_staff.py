"""Writing the blog: drafts, publishing, addresses, pictures and who may do it."""

from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from PIL import Image

from apps.accounts import operators
from apps.blog.models import Article, ArticleImage, Category, Tag


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)


@pytest.fixture
def support(client):
    operator = operators.create_operator(email="support@team.example", name="Sue Port", superuser=False)
    client.force_login(operator)
    return operator


def _png(name="photo.png"):
    buffer = BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


def _post(client, article=None, **data):
    url = (
        reverse("blog_staff:article", kwargs={"article_id": article.pk})
        if article
        else reverse("blog_staff:article_new")
    )
    return client.post(url, {"title": "First steps", "action": "draft", **data})


@pytest.mark.django_db
def test_a_draft_needs_only_its_title_and_takes_the_writer_as_author(client, support):
    response = _post(client)

    article = Article.objects.get()
    assert response.status_code == 302
    assert (article.status, article.slug, article.published_at) == ("draft", "first-steps", None)
    assert article.author == support


@pytest.mark.django_db
def test_publishing_needs_the_description_and_the_text(client, support):
    response = _post(client, action="publish")

    assert response.status_code == 200
    assert set(response.context["form"].errors) == {"excerpt", "content_markdown"}
    assert not Article.objects.exists()


@pytest.mark.django_db
def test_publishing_dates_the_article_and_keeps_its_labels(client, support):
    _post(
        client,
        action="publish",
        excerpt="Short",
        content_markdown="Text",
        category_name="Tips",
        tag_names="Reels, reels, Stories",
    )

    article = Article.objects.get()
    assert article.status == "published"
    assert article.published_at is not None
    assert article.category.slug == "tips"
    assert sorted(article.tags.values_list("slug", flat=True)) == ["reels", "stories"]


@pytest.mark.django_db
def test_a_label_no_article_carries_is_dropped(client, support):
    _post(client, category_name="Tips", tag_names="Reels")
    article = Article.objects.get()

    _post(client, article, category_name="News", tag_names="")

    assert list(Category.objects.values_list("name", flat=True)) == ["News"]
    assert not Tag.objects.exists()


@pytest.mark.django_db
def test_two_articles_never_share_an_address_nor_take_one_of_the_api(client, support):
    _post(client)
    _post(client)
    _post(client, title="Search")

    assert sorted(Article.objects.values_list("slug", flat=True)) == ["first-steps", "first-steps-2", "search-2"]


@pytest.mark.django_db
def test_a_cover_must_be_a_picture(client, support):
    fake = SimpleUploadedFile("cover.png", b"<html>not a picture</html>", content_type="image/png")

    response = _post(client, cover=fake)

    assert "cover" in response.context["form"].errors
    assert not Article.objects.exists()


@pytest.mark.django_db
def test_a_cover_is_stored_under_the_public_blog_prefix(client, support):
    _post(client, cover=_png())

    assert Article.objects.get().cover.name.startswith("blog/covers/")


@pytest.mark.django_db
def test_a_picture_of_the_text_is_sent_listed_and_removed(client, support):
    _post(client)
    article = Article.objects.get()
    upload = reverse("blog_staff:image_upload", kwargs={"article_id": article.pk})

    refused = client.post(upload, {"image": SimpleUploadedFile("x.png", b"nope", content_type="image/png")})
    assert not ArticleImage.objects.exists()
    assert "JPEG" in refused.content.decode()

    listed = client.post(upload, {"image": _png(), "alt": "A chart"})
    image = ArticleImage.objects.get()
    assert image.image.name.startswith("blog/images/")
    assert f"![A chart]({image.image.url})" in listed.content.decode()

    other = Article.objects.create(title="Other", slug="other")
    wrong = reverse("blog_staff:image_delete", kwargs={"article_id": other.pk, "image_id": image.pk})
    assert client.post(wrong).status_code == 404

    client.post(reverse("blog_staff:image_delete", kwargs={"article_id": article.pk, "image_id": image.pk}))
    assert not ArticleImage.objects.exists()


@pytest.mark.django_db
def test_removing_an_article_takes_its_pictures(client, support):
    _post(client)
    article = Article.objects.get()
    client.post(reverse("blog_staff:image_upload", kwargs={"article_id": article.pk}), {"image": _png()})

    client.post(reverse("blog_staff:article_delete", kwargs={"article_id": article.pk}))

    assert not Article.objects.exists()
    assert not ArticleImage.objects.exists()


@pytest.mark.django_db
def test_the_preview_drops_what_is_not_text(client, support):
    response = client.post(reverse("blog_staff:preview"), {"content_markdown": "## Title\n\n<script>x</script>"})

    assert "<h2>Title</h2>" in response.content.decode()
    assert "<script" not in response.content.decode()


@pytest.mark.django_db
def test_a_customer_writes_nothing(client, user, org_owner):
    client.force_login(user)

    assert _post(client).status_code == 403
    assert not Article.objects.exists()


@pytest.mark.django_db
def test_a_publication_date_is_read_and_shown_in_brasilia_time(client, support):
    _post(client, published_at="2027-01-05T09:30")

    article = Article.objects.get()
    assert article.published_at.isoformat() == "2027-01-05T12:30:00+00:00"
    page = client.get(reverse("blog_staff:article", kwargs={"article_id": article.pk}))
    assert 'value="2027-01-05T09:30"' in page.content.decode()


@pytest.mark.django_db
def test_the_placeholders_are_created_once_and_removed_alone(client, support):
    _post(client)
    call_command("seed_blog_placeholders")
    call_command("seed_blog_placeholders")

    placeholders = Article.objects.filter(slug__startswith="exemplo-")
    assert placeholders.count() >= 5
    assert all(article.status == "published" and article.cover for article in placeholders)
    assert ArticleImage.objects.filter(article__in=placeholders).exists()

    call_command("seed_blog_placeholders", "--remove")

    assert list(Article.objects.values_list("slug", flat=True)) == ["first-steps"]
    assert not Tag.objects.exists()


@pytest.mark.django_db
def test_the_seo_choices_are_kept_and_the_sharing_image_can_be_removed(client, support):
    _post(client, seo_title="Search title", focus_keyword="scheduling", noindex="on", social_image=_png())
    article = Article.objects.get()
    assert (article.seo_title, article.focus_keyword, article.noindex) == ("Search title", "scheduling", True)
    assert article.social_image.name.startswith("blog/social/")

    _post(client, article, remove_social_image="on")

    assert not Article.objects.get().social_image
