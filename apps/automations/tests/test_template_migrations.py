"""The stock templates' redraw (``0009``) over rows that already exist."""

import importlib

import pytest
from django.apps import apps as global_apps

from apps.automations import flow
from apps.automations.models import FlowTemplate

seed = importlib.import_module("apps.automations.migrations.0005_seed_flow_templates")
redraw = importlib.import_module("apps.automations.migrations.0009_templates_wait_and_end")

SEEDED = {entry["name"]: entry["graph"] for entry in seed.TEMPLATES}


@pytest.mark.django_db
def test_only_a_template_nobody_touched_is_redrawn():
    untouched, edited = "Isca simples", "Lista de espera"
    changed = {**SEEDED[edited], "nodes": SEEDED[edited]["nodes"][:2]}
    FlowTemplate.objects.filter(name=untouched).update(graph=SEEDED[untouched])
    FlowTemplate.objects.filter(name=edited).update(graph=changed)
    FlowTemplate.objects.filter(name="Direct com link").delete()

    redraw.redraw(global_apps, None)

    assert FlowTemplate.objects.get(name=untouched).graph == redraw.GRAPHS[untouched]
    assert FlowTemplate.objects.get(name=edited).graph == changed
    assert not FlowTemplate.objects.filter(name="Direct com link").exists()


def test_every_redrawn_template_may_be_switched_on():
    """Each one compiles clean, and has a drawing for every template the seed wrote."""
    assert set(redraw.GRAPHS) == set(SEEDED)
    for name, graph in redraw.GRAPHS.items():
        compiled = flow.compile_graph(graph)
        assert compiled.can_act, name
        assert compiled.warnings == [] and compiled.activation_error == "", name
        ids = {node["id"] for node in graph["nodes"]}
        assert all(edge["from"] in ids and edge["to"] in ids for edge in graph["edges"]), name
        assert not any(
            node["type"] == "end" for node in graph["nodes"] if node["id"] in {e["from"] for e in graph["edges"]}
        )


message_seed = importlib.import_module("apps.automations.migrations.0011_seed_message_flow_templates")


def test_every_message_template_may_be_switched_on():
    """Each one compiles clean as a message flow, with every reply button leading somewhere."""
    sources = set()
    for entry in message_seed.TEMPLATES:
        name, graph = entry["name"], entry["graph"]
        kind, source = flow.trigger_kind(graph)
        assert kind == "message", name
        sources.add(source)
        compiled = flow.compile_graph(graph, public_replies=False)
        assert compiled.can_act and compiled.message_source == source, name
        assert compiled.warnings == [] and compiled.activation_error == "", (name, compiled.warnings)
        ids = {node["id"] for node in graph["nodes"]}
        assert all(edge["from"] in ids and edge["to"] in ids for edge in graph["edges"]), name
        for node in graph["nodes"]:
            buttons = node["data"].get("buttons", [])
            assert all(len(button["title"]) <= 20 for button in buttons), name
            wired = {edge.get("branch") for edge in graph["edges"] if edge["from"] == node["id"]}
            replies = [str(i) for i, button in enumerate(buttons) if button["type"] == "reply"]
            assert set(replies) <= wired, name
    assert sources == {"", "story_reply", "story_mention", "share", "ad"}


@pytest.mark.django_db
def test_the_message_seed_leaves_an_edited_template_alone():
    edited = "Resposta ao story"
    FlowTemplate.objects.filter(name=edited).update(description="Reescrito")
    FlowTemplate.objects.filter(name="Atendimento de anúncio").delete()

    message_seed.seed(global_apps, None)

    assert FlowTemplate.objects.get(name=edited).description == "Reescrito"
    assert FlowTemplate.objects.filter(name="Atendimento de anúncio").count() == 1
