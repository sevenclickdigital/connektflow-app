from django import forms
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.media_library.validators import image_storage_filename

from . import services
from .models import Article

_INPUT = "form-input-styled w-full"
_MARKDOWN = "form-input-styled w-full font-mono text-sm leading-6"

#: What a cover or a picture of the text may be: the site shows them to anyone.
IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")
IMAGE_MAX_BYTES = 5 * 1024 * 1024


def clean_image(upload):
    """``upload`` renamed for storage, or a validation error when it is not an accepted picture."""
    name = image_storage_filename(upload, IMAGE_TYPES)
    if not name or upload.size > IMAGE_MAX_BYTES:
        raise forms.ValidationError(_("The image must be a JPEG, PNG or WebP of up to 5 MB."))
    upload.name = name
    return upload


class PublicationDateField(forms.DateTimeField):
    """A date and time as the browser's ``datetime-local`` input sends it."""

    input_formats = ["%Y-%m-%dT%H:%M"]


class AuthorField(forms.ModelChoiceField):
    """A team account, listed by its name."""

    def label_from_instance(self, obj) -> str:
        return obj.name.strip() or obj.email


class ArticleForm(forms.ModelForm):
    """An article as the team writes it; ``publish`` says which button sent it.

    A draft needs only its title. Publishing needs the short description and
    the text too, and gives the article today's date when none was chosen. A
    new article sent without an author is its writer's.
    """

    category_name = forms.CharField(label=_("Category"), max_length=80, required=False)
    tag_names = forms.CharField(label=_("Tags"), max_length=500, required=False, help_text=_("Separated by commas."))
    # Checked by ``clean_image``, not by Pillow: the stored name must come from the file's own bytes.
    cover = forms.FileField(label=_("Cover image"), required=False)
    remove_cover = forms.BooleanField(label=_("Remove the cover"), required=False)
    social_image = forms.FileField(
        label=_("Image for sharing"),
        required=False,
        help_text=_("Shown when the article's link is shared. Ideally 1200 × 630. Left empty, the cover is used."),
    )
    remove_social_image = forms.BooleanField(label=_("Remove this image"), required=False)

    class Meta:
        model = Article
        fields = [
            "title",
            "slug",
            "excerpt",
            "content_markdown",
            "cover_alt",
            "author",
            "published_at",
            "seo_title",
            "seo_description",
            "focus_keyword",
            "canonical_url",
            "noindex",
        ]
        labels = {
            "title": _("Title"),
            "slug": _("Address"),
            "excerpt": _("Short description"),
            "content_markdown": _("Text"),
            "cover_alt": _("Description of the cover"),
            "author": _("Author"),
            "published_at": _("Publication date"),
            "seo_title": _("Title for search engines"),
            "seo_description": _("Description for search engines"),
            "focus_keyword": _("Main keyword"),
            "canonical_url": _("Canonical address"),
            "noindex": _("Keep this article out of search engines"),
        }
        help_texts = {
            "slug": _("The end of the article's address on the site. Left empty, it comes from the title."),
            "excerpt": _("Shown in the lists of articles and in search results. Up to 300 characters."),
            "cover_alt": _("What the image shows, for those who cannot see it."),
            "published_at": _("Brasília time. A future date keeps the article off the site until then."),
            "seo_title": _("Up to 70 characters. Left empty, the article's title is used."),
            "seo_description": _("Up to 160 characters. Left empty, the short description is used."),
            "focus_keyword": _("What someone would search to find this article."),
            "canonical_url": _("Only when this text was first published at another address."),
        }
        widgets = {
            "title": forms.TextInput(attrs={"class": _INPUT}),
            "slug": forms.TextInput(attrs={"class": _INPUT}),
            "excerpt": forms.Textarea(attrs={"class": _INPUT, "rows": 3, "maxlength": 300}),
            "content_markdown": forms.Textarea(
                attrs={
                    "class": _MARKDOWN,
                    "rows": 24,
                    "x-ref": "content",
                    "@keydown": "markdownFormat.shortcut($event)",
                }
            ),
            "cover_alt": forms.TextInput(attrs={"class": _INPUT}),
            "seo_title": forms.TextInput(attrs={"class": _INPUT, "maxlength": 70}),
            "seo_description": forms.Textarea(attrs={"class": _INPUT, "rows": 3, "maxlength": 160}),
            "focus_keyword": forms.TextInput(attrs={"class": _INPUT}),
            "canonical_url": forms.URLInput(attrs={"class": _INPUT, "placeholder": "https://"}),
            "author": forms.Select(attrs={"class": _INPUT}),
            "published_at": forms.DateTimeInput(
                attrs={"class": _INPUT, "type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
        }
        field_classes = {"published_at": PublicationDateField, "author": AuthorField}

    def __init__(self, *args, publish: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.publish = publish
        self._writer = self.instance.author
        self.fields["slug"].required = False
        author = self.fields["author"]
        assert isinstance(author, AuthorField)
        author.queryset = get_user_model().objects.filter(is_staff=True, is_active=True).order_by("name")
        for name in ("category_name", "tag_names"):
            self.fields[name].widget.attrs["class"] = _INPUT
        self.fields["category_name"].widget.attrs["list"] = "blog-categories"
        # The SEO box's preview of a search result follows these as they are typed.
        for name in ("excerpt", "seo_title", "seo_description", "slug"):
            self.fields[name].widget.attrs.update(
                {"x-init": f"snippet.{name} = $el.value", "@input": f"snippet.{name} = $el.value"}
            )
        if self.instance.pk:
            self.fields["category_name"].initial = self.instance.category.name if self.instance.category else ""
            self.fields["tag_names"].initial = ", ".join(tag.name for tag in self.instance.tags.all())

    def clean_title(self):
        return " ".join(self.cleaned_data["title"].split())

    def clean_cover(self):
        upload = self.cleaned_data.get("cover")
        return clean_image(upload) if upload else None

    def clean_social_image(self):
        upload = self.cleaned_data.get("social_image")
        return clean_image(upload) if upload else None

    def clean(self):
        cleaned = super().clean()
        title = cleaned.get("title")
        if title:
            slug = services.unique_slug(Article, cleaned.get("slug") or title, instance=self.instance, max_length=220)
            if slug:
                cleaned["slug"] = slug
            else:
                self.add_error("slug", _("Write an address with letters or numbers."))
        if self.publish:
            for name in ("excerpt", "content_markdown"):
                if not (cleaned.get(name) or "").strip():
                    self.add_error(name, _("Fill this in before publishing."))
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        article = super().save(commit=False)
        if not article.pk and article.author is None:
            article.author = self._writer
        replaced = []
        stored = Article.objects.filter(pk=article.pk).first() if article.pk else None
        for name in ("cover", "social_image"):
            before = getattr(stored, name) if stored else None
            if self.cleaned_data.get(name):
                setattr(article, name, self.cleaned_data[name])
            elif self.cleaned_data.get(f"remove_{name}") and before:
                setattr(article, name, "")
            else:
                continue
            if before:
                replaced.append(before)
        if self.publish:
            article.status = Article.Status.PUBLISHED
            article.published_at = article.published_at or timezone.now()
        else:
            article.status = Article.Status.DRAFT
        article.category = services.category_named(self.cleaned_data.get("category_name", ""))
        article.save()
        services.set_tags(article, self.cleaned_data.get("tag_names", ""))
        services.drop_unused_labels()
        transaction.on_commit(lambda: [before.delete(save=False) for before in replaced])
        return article
