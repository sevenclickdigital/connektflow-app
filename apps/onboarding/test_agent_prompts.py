"""The ready-made requests for the customers' AI agent: reading a request's
blanks, who writes them, and where each one is offered."""

import importlib
import json

import pytest
from django.apps import apps as global_apps
from django.contrib.auth.models import AnonymousUser
from django.template.loader import render_to_string
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.mcp.tools import all_tools
from apps.onboarding import agent_prompts
from apps.onboarding.models import AgentPrompt, PageHelpVideo


def _user(email, *, staff=False):
    return User.objects.create_user(email=email, password="x", tos_accepted_at=timezone.now(), is_staff=staff)


def test_a_request_is_split_at_its_blanks():
    read = agent_prompts.parse(
        "Para {marca} em {redes}: [[Tema]] como [[Formato: carrossel | reels ]]. De novo: [[tema]]."
    )

    assert read["fields"] == [
        {"key": "field:tema", "label": "Tema", "kind": "text", "options": []},
        {"key": "field:formato", "label": "Formato", "kind": "choice", "options": ["carrossel", "reels"]},
    ]
    assert read["parts"] == [
        {"text": "Para "},
        {"blank": "brand"},
        {"text": " em "},
        {"blank": "networks"},
        {"text": ": "},
        {"blank": "field:tema"},
        {"text": " como "},
        {"blank": "field:formato"},
        {"text": ". De novo: "},
        {"blank": "field:tema"},
        {"text": "."},
    ]


def test_the_month_blank_offers_the_coming_twelve_months():
    from datetime import date

    from django.utils import translation

    assert agent_prompts.parse("Para {mes}.")["parts"] == [{"text": "Para "}, {"blank": "month"}, {"text": "."}]
    with translation.override("en"):
        months = agent_prompts.coming_months(date(2026, 11, 20))
    assert months[:3] == ["November 2026", "December 2026", "January 2027"]
    assert (len(months), months[-1]) == (12, "October 2027")


def test_a_text_without_blanks_and_an_empty_blank_are_left_as_written():
    assert agent_prompts.parse("Só texto.") == {"parts": [{"text": "Só texto."}], "fields": []}
    assert agent_prompts.parse("a [[ ]] b")["parts"] == [{"text": "a "}, {"text": "[[ ]]"}, {"text": " b"}]


@pytest.mark.django_db
def test_the_first_requests_name_only_tools_the_agent_has():
    """The seeded requests tell the agent which tools to use: each name must exist."""
    names = {tool.name for tool in all_tools()}
    seeded = list(AgentPrompt.objects.all())

    assert seeded
    for prompt in seeded:
        assert "list_brands" in prompt.body
        assert set(prompt.pages) <= set(PageHelpVideo.Page.values)
        for word in (
            prompt.body.replace("(", " ")
            .replace(")", " ")
            .replace(",", " ")
            .replace(".", " ")
            .replace(":", " ")
            .split()
        ):
            if "_" in word and word.islower() and not word.startswith(("[", "{")):
                assert word in names or word in {"brand_id", "social_account_id", "target_date", "due_date"}, word


@pytest.mark.django_db
def test_the_checklist_request_is_reworded_only_where_it_is_as_seeded():
    """Over rows that exist when the migration runs: the seeded sentence comes to name
    create_task's own checklists; a request the operator reworded stays theirs."""
    reword = importlib.import_module("apps.onboarding.migrations.0010_checklist_request_in_one_call")
    seeded = AgentPrompt.objects.create(
        category="Tarefas", title="Seeded", body=f"Crie com create_task. Coloque o prazo, {reword.SEEDED} roteiro."
    )
    reworded = AgentPrompt.objects.create(
        category="Tarefas", title="Reworded", body="Depois use add_task_checklist para os passos."
    )
    other = AgentPrompt.objects.create(category="Tarefas", title="Other", body="Veja com list_tasks.")

    reword.forwards(global_apps, None)

    for prompt in (seeded, reworded, other):
        prompt.refresh_from_db()
    assert seeded.body == f"Crie com create_task. Coloque o prazo, {reword.IN_ONE_CALL} roteiro."
    assert reworded.body == "Depois use add_task_checklist para os passos."
    assert other.body == "Veja com list_tasks."

    reword.backwards(global_apps, None)

    seeded.refresh_from_db()
    assert seeded.body == f"Crie com create_task. Coloque o prazo, {reword.SEEDED} roteiro."


@pytest.mark.django_db
def test_only_the_operator_writes_requests(client):
    AgentPrompt.objects.all().delete()
    new = reverse("onboarding_staff:agent_prompt_new")
    written = {
        "pages": ["ideas", "calendar"],
        "category": "Planejamento",
        "title": "Ideias",
        "body": "Para {marca}",
        "is_published": "1",
    }

    client.force_login(_user("customer@example.com"))
    assert client.get(reverse("onboarding_staff:agent_prompts")).status_code != 200
    client.post(new, written)
    assert not AgentPrompt.objects.exists()

    client.force_login(_user("op@example.com", staff=True))
    assert client.get(reverse("onboarding_staff:agent_prompts")).status_code == 200
    assert client.post(new, {**written, "body": ""}).status_code == 200
    assert not AgentPrompt.objects.exists()

    client.post(new, {**written, "pages": ["nowhere"]})
    prompt = AgentPrompt.objects.get()
    assert (prompt.pages, prompt.title, prompt.is_published) == ([], "Ideias", True)

    edit = reverse("onboarding_staff:agent_prompt_edit", kwargs={"prompt_id": prompt.pk})
    assert client.get(edit).status_code == 200
    client.post(edit, {**written, "title": "Ideias da semana"})
    prompt.refresh_from_db()
    assert (prompt.pages, prompt.title) == (["calendar", "ideas"], "Ideias da semana")

    client.post(reverse("onboarding_staff:agent_prompt_delete", kwargs={"prompt_id": prompt.pk}))
    assert not AgentPrompt.objects.exists()


def _banner(tab):
    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    return render_to_string("composer/partials/_ideas_hero.html", {"tab": tab}, request=request)


@pytest.mark.django_db
def test_a_banner_offers_the_published_requests_that_name_its_page():
    AgentPrompt.objects.all().delete()
    AgentPrompt.objects.create(
        pages=["calendar", "tasks"], category="Artes", title="Pedir arte", body="Arte para {marca}: [[Tema]]"
    )
    AgentPrompt.objects.create(pages=["tasks"], category="Artes", title="Rascunho", body="x", is_published=False)
    AgentPrompt.objects.create(pages=["inbox"], category="Atendimento", title="Responder", body="y")

    tasks = _banner("tasks")
    assert '@click="asking = true"' in tasks
    assert "Pedir arte" in tasks
    assert "Rascunho" not in tasks
    assert "Responder" not in tasks
    assert "Pedir arte" in _banner("calendar")
    assert '@click="asking = true"' not in _banner("ideas")


@pytest.mark.django_db
def test_a_request_s_text_reaches_the_page_as_data_not_as_markup():
    AgentPrompt.objects.all().delete()
    AgentPrompt.objects.create(
        pages=["tasks"], category="</script><b>", title="'); alert(1)", body="<img src=x onerror=alert(1)>"
    )

    banner = _banner("tasks")
    assert "<img src=x" not in banner
    assert "</script><b>" not in banner
    data = json.loads(
        banner.split('<script id="agent-prompts-tasks" type="application/json">')[1].split("</script>")[0]
    )
    assert data["prompts"][0]["title"] == "'); alert(1)"


@pytest.mark.django_db
def test_the_builder_keeps_a_category_together_and_names_each_brand_s_networks(organization):
    from apps.social_accounts.models import SocialAccount
    from apps.workspaces.models import Workspace

    AgentPrompt.objects.all().delete()
    for position, (category, title) in enumerate([("Textos", "a"), ("Artes", "b"), ("Textos", "c")]):
        AgentPrompt.objects.create(category=category, title=title, body="x", position=position)
    brand = Workspace.objects.create(name="Marca", organization=organization)
    other = Workspace.objects.create(name="Outra", organization=organization)
    for workspace, platform, status in [
        (brand, "instagram", SocialAccount.ConnectionStatus.CONNECTED),
        (brand, "facebook", SocialAccount.ConnectionStatus.DISCONNECTED),
        (other, "threads", SocialAccount.ConnectionStatus.CONNECTED),
    ]:
        SocialAccount.objects.create(
            workspace=workspace,
            platform=platform,
            account_platform_id=f"{platform}-1",
            account_name=platform,
            connection_status=status,
        )

    built = agent_prompts.builder(agent_prompts.published(), [brand, other])

    assert [prompt["title"] for prompt in built["prompts"]] == ["a", "c", "b"]
    assert built["brands"] == [
        {"name": "Marca", "networks": ["Instagram"]},
        {"name": "Outra", "networks": ["Threads"]},
    ]
    assert agent_prompts.builder(agent_prompts.published("nowhere"), [brand]) is None


@pytest.mark.django_db
def test_every_request_ends_asking_the_agent_to_show_a_table_and_wait_for_a_yes():
    from django.utils import translation

    AgentPrompt.objects.all().delete()
    AgentPrompt.objects.create(category="Planejamento", title="a", body="Grave cada ideia com create_idea.")
    AgentPrompt.objects.create(category="Textos", title="b", body="Agende direto com schedule_post.")

    with translation.override("pt-br"):
        built = agent_prompts.builder(agent_prompts.published(), [])

    for prompt in built["prompts"]:
        closing = prompt["parts"][-1]["text"]
        assert closing.startswith("\n\n")
        assert "tabela" in closing and "sim, pode enviar para o servidor" in closing
