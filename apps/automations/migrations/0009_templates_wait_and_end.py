"""Put the wait and the end steps into the stock templates.

The five flows seeded by ``0005`` were drawn before those two steps existed.
Each now ends its main path on an ``end`` step, and the comment reply that
tells the person to look at their messages waits fifteen seconds, so it is
posted after the message it talks about instead of beside it. The flow with
only a comment reply waits before answering.

**Only a template nobody touched is redrawn.** A row is replaced when its
graph is still exactly the one ``0005`` wrote; one the operator edited,
renamed or deleted is left as it is, for the reason given there. Flows
already started from a template keep no link to it and do not change.

The previous release reads these graphs while this runs: its engine passes
through a step it does not know, and its editor draws it as one that does
not run yet.

The reverse does nothing: by then the rows may have been edited.
"""

import importlib

from django.db import migrations

#: Each template's new drawing, by the name ``0005`` gave it. Written out in
#: full, like the seed: this is what a customer starts from.
GRAPHS = {
    "Resposta no comentário": {
        "nodes": [
            {
                "id": "trigger",
                "type": "trigger_comment",
                "x": 320,
                "y": 40,
                "data": {"keywords": [], "exclude_keywords": [], "match_mode": "contains", "top_level_only": True},
            },
            {"id": "wait", "type": "delay", "x": 320, "y": 230, "data": {"amount": 15, "unit": "seconds"}},
            {
                "id": "reply",
                "type": "reply_comment",
                "x": 320,
                "y": 420,
                "data": {"text": "Obrigado pelo comentário, {sender_name}! 🧡"},
            },
            {"id": "end", "type": "end", "x": 320, "y": 610, "data": {}},
        ],
        "edges": [{"from": "trigger", "to": "wait"}, {"from": "wait", "to": "reply"}, {"from": "reply", "to": "end"}],
    },
    "Direct com link": {
        "nodes": [
            {
                "id": "trigger",
                "type": "trigger_comment",
                "x": 320,
                "y": 40,
                "data": {"keywords": [], "exclude_keywords": [], "match_mode": "contains", "top_level_only": True},
            },
            {
                "id": "dm",
                "type": "send_dm",
                "x": 320,
                "y": 230,
                "data": {
                    "text": "Oi {sender_name}! É só tocar no botão abaixo 👇",
                    "buttons": [{"type": "url", "title": "Abrir", "url": ""}],
                },
            },
            {"id": "end", "type": "end", "x": 320, "y": 470, "data": {}},
        ],
        "edges": [{"from": "trigger", "to": "dm"}, {"from": "dm", "to": "end"}],
    },
    "Isca simples": {
        "nodes": [
            {
                "id": "trigger",
                "type": "trigger_comment",
                "x": 320,
                "y": 40,
                "data": {"keywords": [], "exclude_keywords": [], "match_mode": "contains", "top_level_only": True},
            },
            {
                "id": "dm",
                "type": "send_dm",
                "x": 170,
                "y": 230,
                "data": {
                    "text": "Oi {sender_name}! Aqui está o que você pediu 🎁",
                    "buttons": [{"type": "url", "title": "Acessar agora", "url": ""}],
                },
            },
            {"id": "wait", "type": "delay", "x": 470, "y": 230, "data": {"amount": 15, "unit": "seconds"}},
            {
                "id": "public",
                "type": "reply_comment",
                "x": 470,
                "y": 420,
                "data": {"text": "Te mandei no direct, {sender_name}! 💌"},
            },
            {"id": "end", "type": "end", "x": 470, "y": 610, "data": {}},
        ],
        "edges": [
            {"from": "trigger", "to": "dm"},
            {"from": "trigger", "to": "wait"},
            {"from": "wait", "to": "public"},
            {"from": "public", "to": "end"},
        ],
    },
    "Lista de espera": {
        "nodes": [
            {
                "id": "trigger",
                "type": "trigger_comment",
                "x": 320,
                "y": 40,
                "data": {"keywords": [], "exclude_keywords": [], "match_mode": "contains", "top_level_only": True},
            },
            {
                "id": "ask",
                "type": "send_dm",
                "x": 170,
                "y": 230,
                "data": {
                    "text": "Oi {sender_name}! As vagas abrem em breve.\n\nQuer que eu te avise em primeira mão?",
                    "buttons": [{"type": "reply", "title": "Quero ser avisado"}],
                },
            },
            {
                "id": "confirm",
                "type": "send_dm",
                "x": 170,
                "y": 500,
                "data": {"text": "Prontinho! Você está na lista 🎉"},
            },
            {"id": "end", "type": "end", "x": 170, "y": 690, "data": {}},
            {"id": "wait", "type": "delay", "x": 470, "y": 230, "data": {"amount": 15, "unit": "seconds"}},
            {
                "id": "public",
                "type": "reply_comment",
                "x": 470,
                "y": 420,
                "data": {"text": "Anotado, {sender_name}! Te chamo no direct 👀"},
            },
        ],
        "edges": [
            {"from": "trigger", "to": "ask"},
            {"from": "ask", "to": "confirm", "branch": "0"},
            {"from": "confirm", "to": "end"},
            {"from": "trigger", "to": "wait"},
            {"from": "wait", "to": "public"},
        ],
    },
    "Isca para seguidores": {
        "nodes": [
            {
                "id": "trigger",
                "type": "trigger_comment",
                "x": 320,
                "y": 40,
                "data": {
                    "keywords": ["guia"],
                    "exclude_keywords": ["grátis", "spam"],
                    "match_mode": "contains",
                    "top_level_only": True,
                },
            },
            {
                "id": "open",
                "type": "send_dm",
                "x": 170,
                "y": 230,
                "data": {
                    "text": "Oi {sender_name}! Que bom que você quer o guia 😊\n"
                    "\n"
                    "Toca no botão abaixo e eu te envio agora.",
                    "buttons": [{"type": "reply", "title": "Quero o guia"}],
                },
            },
            {
                "id": "check",
                "type": "condition",
                "x": 170,
                "y": 500,
                "data": {"field": "follows_us", "operator": "is_true", "value": ""},
            },
            {
                "id": "deliver",
                "type": "send_card",
                "x": 20,
                "y": 690,
                "data": {
                    "text": "Aqui está o seu guia 🎁",
                    "image_url": "",
                    "buttons": [{"type": "url", "title": "Baixar o guia", "url": ""}],
                },
            },
            {"id": "end", "type": "end", "x": 20, "y": 960, "data": {}},
            {
                "id": "ask",
                "type": "send_dm",
                "x": 320,
                "y": 690,
                "data": {
                    "text": "Quase lá! O guia é exclusivo para seguidores.\n"
                    "\n"
                    'Me segue aqui e depois toca em "Já segui" 👇',
                    "buttons": [{"type": "reply", "title": "Já segui"}],
                },
            },
            {"id": "wait", "type": "delay", "x": 620, "y": 230, "data": {"amount": 15, "unit": "seconds"}},
            {
                "id": "public",
                "type": "reply_comment",
                "x": 620,
                "y": 420,
                "data": {"text": "Te mandei no direct, {sender_name}! 💌"},
            },
        ],
        "edges": [
            {"from": "trigger", "to": "open"},
            {"from": "open", "to": "check", "branch": "0"},
            {"from": "check", "to": "deliver", "branch": "true"},
            {"from": "deliver", "to": "end"},
            {"from": "check", "to": "ask", "branch": "false"},
            {"from": "ask", "to": "check", "branch": "0"},
            {"from": "trigger", "to": "wait"},
            {"from": "wait", "to": "public"},
        ],
    },
}


def redraw(apps, schema_editor):
    FlowTemplate = apps.get_model("automations", "FlowTemplate")
    seeded = importlib.import_module("apps.automations.migrations.0005_seed_flow_templates").TEMPLATES
    for entry in seeded:
        for template in FlowTemplate.objects.filter(name=entry["name"]):
            if template.graph == entry["graph"]:
                template.graph = GRAPHS[entry["name"]]
                template.save(update_fields=["graph"])


class Migration(migrations.Migration):
    dependencies = [
        ("automations", "0008_flow_run_timers"),
    ]

    operations = [
        migrations.RunPython(redraw, migrations.RunPython.noop),
    ]
