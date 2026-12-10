"""The articles of the public site's blog.

Written by the team under ``/staff/blog/`` and read by the site through the
public API (``apps.blog.api``). Nothing here belongs to a customer: there is
no organization or workspace on these rows.
"""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Category(models.Model):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=90, unique=True)

    class Meta:
        db_table = "blog_category"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Tag(models.Model):
    name = models.CharField(max_length=50, unique=True)
    slug = models.SlugField(max_length=60, unique=True)

    class Meta:
        db_table = "blog_tag"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Article(models.Model):
    """One article. The site shows it once it is published and its date has come.

    ``published_at`` in the future is a scheduled article: the API starts
    returning it at that moment, with no task involved.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        PUBLISHED = "published", _("Published")

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True)
    excerpt = models.CharField(max_length=300, blank=True, default="")
    content_markdown = models.TextField(blank=True, default="")
    cover = models.ImageField(upload_to="blog/covers/", blank=True, default="")
    cover_alt = models.CharField(max_length=200, blank=True, default="")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="blog_articles"
    )
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="articles")
    tags = models.ManyToManyField(Tag, blank=True, related_name="articles")
    # What search engines and link previews are told about the article. Each
    # one left empty falls back to the article's own (``apps.blog.seo``).
    seo_title = models.CharField(max_length=70, blank=True, default="")
    seo_description = models.CharField(max_length=160, blank=True, default="")
    focus_keyword = models.CharField(max_length=100, blank=True, default="")
    social_image = models.ImageField(upload_to="blog/social/", blank=True, default="")
    canonical_url = models.URLField(max_length=300, blank=True, default="")
    noindex = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "blog_article"
        ordering = ["-published_at", "-id"]
        indexes = [models.Index(fields=["status", "-published_at"], name="blog_article_public_idx")]

    def __str__(self):
        return self.title


class ArticleImage(models.Model):
    """A picture placed inside an article's text."""

    article = models.ForeignKey(Article, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="blog/images/")
    alt = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "blog_article_image"
        ordering = ["id"]
