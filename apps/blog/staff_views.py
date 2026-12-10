"""The team's blog screens, under ``/staff/blog/``: the articles and the editor.

Access is ``staff_required`` (``apps.accounts.decorators``): support and
superadmin both write and publish.
"""

import functools

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.forms import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.decorators import staff_required
from apps.common.rich_text import render_markdown

from . import services
from .forms import ArticleForm, clean_image
from .models import Article, ArticleImage, Category, Tag

PAGE_SIZE = 30

_ACTIVE = "blog"


def _editorial_time(view):
    """Show and read the view's dates on the blog's clock (``services.EDITORIAL_TIME_ZONE``)."""

    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        with timezone.override(services.EDITORIAL_TIME_ZONE):
            return view(request, *args, **kwargs)

    return wrapped


@staff_required
@require_GET
@_editorial_time
def articles(request):
    status = request.GET.get("status", "")
    queryset = Article.objects.select_related("author", "category").order_by("-updated_at")
    if status in Article.Status.values:
        queryset = queryset.filter(status=status)
    else:
        status = ""
    return render(
        request,
        "blog/staff_articles.html",
        {
            "admin_active": _ACTIVE,
            "page_obj": Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page")),
            "status": status,
            "status_choices": Article.Status.choices,
            "now": timezone.now(),
        },
    )


@staff_required
@require_http_methods(["GET", "POST"])
@_editorial_time
def article_edit(request, article_id=None):
    """Write an article. "Save draft" and "Publish" post the same form; ``action`` tells them apart."""
    article = get_object_or_404(Article, pk=article_id) if article_id else Article(author=request.user)
    if request.method == "POST":
        publish = request.POST.get("action") == "publish"
        form = ArticleForm(request.POST, request.FILES, instance=article, publish=publish)
        if form.is_valid():
            article = form.save()
            messages.success(request, _("Article published.") if publish else _("Draft saved."))
            return redirect("blog_staff:article", article_id=article.pk)
    else:
        form = ArticleForm(instance=article)
    return render(
        request,
        "blog/staff_article_edit.html",
        {
            "admin_active": _ACTIVE,
            "form": form,
            "article": article,
            "images": article.images.all() if article.pk else [],
            "categories": Category.objects.values_list("name", flat=True),
            "tags": Tag.objects.values_list("name", flat=True),
            "site_url": settings.BLOG_SITE_URL,
            "now": timezone.now(),
        },
    )


@staff_required
@require_POST
def article_delete(request, article_id):
    services.delete_article(get_object_or_404(Article, pk=article_id))
    messages.success(request, _("Article removed."))
    return redirect("blog_staff:articles")


@staff_required
@require_POST
def preview(request):
    """The text being written, as the site will show it."""
    html = render_markdown(request.POST.get("content_markdown", ""), images=True)
    return render(request, "blog/partials/_preview.html", {"html": html})


def _images(request, article, error=""):
    return render(
        request, "blog/partials/_images.html", {"article": article, "images": article.images.all(), "error": error}
    )


@staff_required
@require_POST
def image_upload(request, article_id):
    """Store a picture for the article's text and answer with the article's pictures."""
    article = get_object_or_404(Article, pk=article_id)
    upload = request.FILES.get("image")
    if not upload:
        return _images(request, article, _("Choose an image."))
    try:
        clean_image(upload)
    except ValidationError as exc:
        return _images(request, article, exc.messages[0])
    alt = " ".join(request.POST.get("alt", "").split())[:200]
    ArticleImage.objects.create(article=article, image=upload, alt=alt)
    return _images(request, article)


@staff_required
@require_POST
def image_delete(request, article_id, image_id):
    article = get_object_or_404(Article, pk=article_id)
    services.delete_image(get_object_or_404(ArticleImage, pk=image_id, article=article))
    return _images(request, article)
