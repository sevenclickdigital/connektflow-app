"""Changes AI agents propose to a brand's profile, and what the brand does with them.

An agent never writes to the profile: it names a section (a card, or a kind of
item to add), sends that section's fields and they wait as a
``BrandProfileSuggestion``. The values go through the section's own form when
proposed and again when accepted, so a suggestion can only become what a person
could have typed on the page.
"""

from __future__ import annotations

from django import forms as django_forms
from django.utils import timezone
from django.utils.translation import gettext as _

from .forms import CARD_FORMS, ITEM_FORMS, Column, MascotListForm, PaletteForm, TagsInput, TypographyForm
from .models import MAX_OBJECTIONS, BrandProfile, BrandProfileSuggestion
from .services import CARD_TITLES, CONTACT_KINDS, ITEM_TITLES, MAX_OTHER_LINKS, ProfileError, card_instance

#: A brand holds at most this many suggestions waiting for an answer.
MAX_PENDING = 20


def section_title(section: str) -> str:
    """What a section is called on the page: the card's title, or "New <item>" for a kind of item."""
    if section in CARD_TITLES:
        return str(CARD_TITLES[section])
    return _("New: %(item)s") % {"item": ITEM_TITLES[section]} if section in ITEM_TITLES else section


def _as_typed(field: django_forms.Field, value):
    """A proposed value as the form's widget would post it: lists joined for the fields typed as text."""
    if isinstance(field.widget, django_forms.HiddenInput):
        # A whole list sent at once (``forms.MascotListForm``): the form reads it as it came.
        return value if value is not None else ""
    if isinstance(value, (list, tuple)) and not isinstance(field, django_forms.MultipleChoiceField):
        separator = "\n" if isinstance(field.widget, django_forms.Textarea) else ", "
        return separator.join(str(item) for item in value)
    if value is None:
        return ""
    return value


def section_form(profile: BrandProfile, section: str, data=None):
    """The form of a section: a card's over the profile, or a kind of item's for a new one.

    Without ``data`` it is the form as the page opens it; with it, bound to what was typed.
    """
    if section in CARD_FORMS:
        form_class = CARD_FORMS[section]
        return form_class(data, instance=card_instance(profile, form_class))
    if section in ITEM_FORMS:
        return ITEM_FORMS[section](data, profile=profile)
    raise ProfileError(_("Unknown section: %(section)s.") % {"section": section})


def bound_form(profile: BrandProfile, section: str, values: dict):
    """The section's form filled with ``values``.

    Fields the values leave out keep what the form starts with: what a card
    already holds, or a new item's defaults. So a suggestion that names one field
    of a card changes that field only. Fields the form does not have are ignored.
    """
    blank = section_form(profile, section)
    data = {name: _as_typed(field, blank[name].value()) for name, field in blank.fields.items()}
    data.update({name: _as_typed(blank.fields[name], value) for name, value in values.items() if name in blank.fields})
    return section_form(profile, section, data)


def _errors(form) -> str:
    return " ".join(f"{name}: {' '.join(messages)}" for name, messages in form.errors.items())


def propose(profile: BrandProfile, section: str, values: dict, *, reason: str = "", source: str = ""):
    """Keep a change for the brand to decide on. Refused when the section's form would refuse it."""
    if not isinstance(values, dict) or not values:
        raise ProfileError(_("Send the fields to change in values."))
    form = bound_form(profile, section, values)
    known = {name: value for name, value in values.items() if name in form.fields}
    if not known:
        raise ProfileError(
            _("None of the fields sent belong to this section. Its fields: %(fields)s.")
            % {"fields": ", ".join(form.fields)}
        )
    if not form.is_valid():
        raise ProfileError(_errors(form))
    if profile.suggestions.filter(status=BrandProfileSuggestion.Status.PENDING).count() >= MAX_PENDING:
        raise ProfileError(_("This brand already has many suggestions waiting. Ask the team to answer them first."))
    return BrandProfileSuggestion.objects.create(
        profile=profile,
        section=section,
        values=known,
        reason=str(reason or "")[: BrandProfileSuggestion._meta.get_field("reason").max_length],
        source=str(source or "")[: BrandProfileSuggestion._meta.get_field("source").max_length],
    )


def _decide(suggestion: BrandProfileSuggestion, status: str, user) -> None:
    suggestion.status = status
    suggestion.decided_by = user
    suggestion.decided_at = timezone.now()
    suggestion.save(update_fields=["status", "decided_by", "decided_at"])


def accept(suggestion: BrandProfileSuggestion, user, form=None):
    """Write the suggestion into the profile. Returns the form: when it is not valid, nothing was written.

    ``form`` is the section's form as the person changed it before accepting;
    without one the suggestion is accepted as proposed.
    """
    form = form or bound_form(suggestion.profile, suggestion.section, suggestion.values)
    if form.is_valid():
        form.save()
        _decide(suggestion, BrandProfileSuggestion.Status.ACCEPTED, user)
    return form


def dismiss(suggestion: BrandProfileSuggestion, user) -> None:
    _decide(suggestion, BrandProfileSuggestion.Status.DISMISSED, user)


def _shown(field: django_forms.Field, value) -> str:
    """A proposed value in words: a choice by its name, a list with commas."""
    choices = {str(key): str(label) for key, label in getattr(field, "choices", [])}
    items = value if isinstance(value, (list, tuple)) else [value]
    if any(isinstance(item, dict) for item in items):
        # A whole list of a mascot's section: one line per item, its columns joined.
        return "\n".join(
            " — ".join(
                ", ".join(map(str, part)) if isinstance(part, list) else str(part) for part in item.values() if part
            )
            for item in items
            if isinstance(item, dict)
        )
    return ", ".join(choices.get(str(item), str(item)) for item in items if item not in ("", None))


def pending(profile: BrandProfile) -> list[dict]:
    """The suggestions waiting for an answer, each with its fields as the page lists them."""
    rows = []
    for suggestion in profile.suggestions.filter(status=BrandProfileSuggestion.Status.PENDING):
        try:
            form = section_form(profile, suggestion.section)
        except ProfileError:
            # A section the profile no longer has.
            continue
        rows.append(
            {
                "suggestion": suggestion,
                "title": section_title(suggestion.section),
                "fields": [
                    {"label": form.fields[name].label or name, "value": _shown(form.fields[name], value)}
                    for name, value in suggestion.values.items()
                    if name in form.fields
                ],
            }
        )
    return rows


def _limits(field: django_forms.Field) -> str:
    """A field's limits as agents read them in the sections' reference: what goes past them is refused."""
    widget = field.widget
    if isinstance(widget, TagsInput):
        count = f"up to {widget.tag_limit} items" if widget.tag_limit else "items"
        return f" [list: {count} of up to {widget.tag_length} characters]"
    lines = getattr(widget, "max_lines", 0)
    length = getattr(field, "max_length", None)
    if lines and length:
        return f" [up to {lines} lines, {length} characters]"
    return f" [up to {length} characters]" if length else ""


def _column_reference(column: Column) -> str:
    if column.image:
        return f"{column.key}: media_id of one of the mascot's images, or empty"
    if column.lines:
        return f"{column.key}: list of up to {column.lines} sentences, {column.max_length} characters in all"
    if column.rows:
        return f"{column.key}: text, line breaks kept, up to {column.max_length} characters"
    return f"{column.key}: up to {column.max_length} characters"


def sections_reference() -> str:
    """Every section an agent may propose to, with its fields and the values a choice accepts.

    Read from the forms' declared fields, so it follows them; fields a form adds
    when it is built (the brand's addresses, the colours' names and codes, the extra typefaces) are listed by hand.
    """
    lines = []
    for section, form_class in {**CARD_FORMS, **ITEM_FORMS}.items():
        fields = []
        for name, field in form_class.base_fields.items():
            if name == "post":
                continue
            keys = [str(key) for key, _label in getattr(field, "choices", []) if key not in ("", None)]
            fields.append(f"{name} ({'|'.join(keys)})" if keys else f"{name}{_limits(field)}")
        if section == "palette":
            last = PaletteForm.EXTRA
            fields += [f"name_1..name_{last}", f"color_1..color_{last} (#RRGGBB)"]
        if section == "offering":
            fields += [f"objection_1..objection_{MAX_OBJECTIONS}", f"answer_1..answer_{MAX_OBJECTIONS}"]
        if section == "link":
            last = MAX_OTHER_LINKS
            fields += [*CONTACT_KINDS, f"other_label_1..other_label_{last}", f"other_url_1..other_url_{last}"]
            fields.append(f"other_group_1..other_group_{last} (optional: links sharing it are listed together)")
            fields.append(
                f"<address>_use (e.g. whatsapp_use) and other_use_1..other_use_{last} "
                "(optional: when content should send people to that link)"
            )
        if issubclass(form_class, MascotListForm):
            columns = ", ".join(_column_reference(column) for column in form_class.columns)
            fields.append(
                f"{form_class.list_field} [list: up to {form_class.limit} objects of {{{columns}}}; "
                "send the whole list, it replaces the current one]"
            )
        if section == "typography":
            last = TypographyForm.EXTRA
            fields += [f"font_1..font_{last}", f"use_1..use_{last} (what the font is used for)"]
        kind = "adds a new item" if section in ITEM_FORMS else "changes the card"
        lines.append(f"- {section} ({kind}): {', '.join(fields)}")
    return "\n".join(lines)
