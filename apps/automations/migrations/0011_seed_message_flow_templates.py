"""Stock the template shelf with flows that start from a private message.

A template is offered to the kind of flow its own trigger names
(``flow.trigger_kind``): the two drawn for every message are offered to every
message flow, and each of the other four only to the kind of message its
trigger is limited to (a story reply, a story mention, a shared post, an ad).

Seeded the way ``0005`` seeds the comment flows, for the reasons given there:
``get_or_create`` by name, so a template the operator edited, renamed or
deleted is left as it is; no thumbnails; a link button ships without its
address, which the author fills in. The rows are only inserted, so the
previous release, which offers every published template to comment flows, is
the one place they show out of context until the deploy finishes.

The reverse does nothing: by then the rows may have been edited.
"""

from django.db import migrations


def _trigger(source="", *, first_message_only=False, keywords=()):
    return {
        "id": "trigger",
        "type": "trigger_message",
        "x": 320,
        "y": 40,
        "data": {
            "source": source,
            "keywords": list(keywords),
            "exclude_keywords": [],
            "match_mode": "contains",
            "first_message_only": first_message_only,
        },
    }


def _message(node_id, x, y, text, buttons=None):
    data = {"text": text}
    if buttons:
        data["buttons"] = buttons
    return {"id": node_id, "type": "send_dm", "x": x, "y": y, "data": data}


def _end(node_id, x, y):
    return {"id": node_id, "type": "end", "x": x, "y": y, "data": {}}


def _two_paths(trigger, opening, left, right):
    """A message with two buttons, each leading to its own answer and end."""
    return {
        "nodes": [
            trigger,
            opening,
            left,
            _end("end-left", 170, 740),
            right,
            _end("end-right", 470, 740),
        ],
        "edges": [
            {"from": "trigger", "to": opening["id"]},
            {"from": opening["id"], "to": left["id"], "branch": "0"},
            {"from": left["id"], "to": "end-left"},
            {"from": opening["id"], "to": right["id"], "branch": "1"},
            {"from": right["id"], "to": "end-right"},
        ],
    }


TEAM_ANSWER = "Combinado! Alguém da equipe te responde por aqui em instantes."

TEMPLATES = [
    {
        "name": "Boas-vindas no direct",
        "description": "Recebe quem escreve pela primeira vez e oferece dois caminhos.",
        "position": 10,
        "graph": _two_paths(
            _trigger(first_message_only=True),
            _message(
                "welcome",
                320,
                230,
                "Oi {sender_name}! Que bom ter você por aqui.\n\nComo posso te ajudar?",
                [
                    {"type": "reply", "title": "Conhecer os produtos"},
                    {"type": "reply", "title": "Falar com a equipe"},
                ],
            ),
            _message(
                "catalog",
                170,
                500,
                "Aqui está o nosso catálogo:",
                [{"type": "url", "title": "Ver catálogo", "url": ""}],
            ),
            _message("team", 470, 500, TEAM_ANSWER),
        ),
    },
    {
        "name": "Palavra-chave com link",
        "description": "Envia um link quando a mensagem traz a palavra definida no gatilho.",
        "position": 11,
        "graph": {
            "nodes": [
                _trigger(keywords=["quero"]),
                _message(
                    "link",
                    320,
                    230,
                    "Oi {sender_name}! Aqui está o que você pediu:",
                    [{"type": "url", "title": "Acessar agora", "url": ""}],
                ),
                _end("end", 320, 470),
            ],
            "edges": [{"from": "trigger", "to": "link"}, {"from": "link", "to": "end"}],
        },
    },
    {
        "name": "Resposta ao story",
        "description": "Agradece quem respondeu ao story e convida a continuar a conversa.",
        "position": 12,
        "graph": _two_paths(
            _trigger("story_reply"),
            _message(
                "thanks",
                320,
                230,
                "Oi {sender_name}! Obrigado por responder ao nosso story.\n\nQuer saber mais sobre o que você viu?",
                [
                    {"type": "reply", "title": "Quero saber mais"},
                    {"type": "reply", "title": "Falar com a equipe"},
                ],
            ),
            _message(
                "details",
                170,
                500,
                "Perfeito! Aqui estão os detalhes:",
                [{"type": "url", "title": "Ver detalhes", "url": ""}],
            ),
            _message("team", 470, 500, TEAM_ANSWER),
        ),
    },
    {
        "name": "Agradecer menção no story",
        "description": "Agradece quem marcou a conta no próprio story e envia um cupom.",
        "position": 13,
        "graph": {
            "nodes": [
                _trigger("story_mention"),
                _message(
                    "thanks",
                    320,
                    230,
                    "Oi {sender_name}! Vimos que você marcou a gente no seu story. Muito obrigado pelo carinho!\n\n"
                    "Como agradecimento, aqui vai um cupom para a sua próxima compra: OBRIGADO10",
                ),
                _end("end", 320, 470),
            ],
            "edges": [{"from": "trigger", "to": "thanks"}, {"from": "thanks", "to": "end"}],
        },
    },
    {
        "name": "Publicação compartilhada",
        "description": "Responde a quem enviou uma publicação ou um reel e pergunta como ajudar.",
        "position": 14,
        "graph": _two_paths(
            _trigger("share"),
            _message(
                "ask",
                320,
                230,
                "Oi {sender_name}! Recebi a publicação que você enviou.\n\nComo posso te ajudar com ela?",
                [
                    {"type": "reply", "title": "Quero os preços"},
                    {"type": "reply", "title": "Tirar uma dúvida"},
                ],
            ),
            _message(
                "prices",
                170,
                500,
                "Claro! Os preços e as condições estão aqui:",
                [{"type": "url", "title": "Ver preços", "url": ""}],
            ),
            _message("team", 470, 500, "Pode escrever a sua dúvida aqui. Alguém da equipe te responde em instantes."),
        ),
    },
    {
        "name": "Atendimento de anúncio",
        "description": "Recebe quem chegou por um anúncio e encaminha para preços ou para a equipe.",
        "position": 15,
        "graph": _two_paths(
            _trigger("ad"),
            _message(
                "greet",
                320,
                230,
                "Oi {sender_name}! Obrigado pelo interesse no nosso anúncio.\n\nO que você gostaria de saber?",
                [
                    {"type": "reply", "title": "Preços e condições"},
                    {"type": "reply", "title": "Falar com a equipe"},
                ],
            ),
            _message(
                "prices",
                170,
                500,
                "Aqui estão os preços e as condições:",
                [{"type": "url", "title": "Ver condições", "url": ""}],
            ),
            _message("team", 470, 500, TEAM_ANSWER),
        ),
    },
]


def seed(apps, schema_editor):
    FlowTemplate = apps.get_model("automations", "FlowTemplate")
    for entry in TEMPLATES:
        FlowTemplate.objects.get_or_create(
            name=entry["name"],
            defaults={
                "description": entry["description"],
                "graph": entry["graph"],
                "position": entry["position"],
                "is_published": True,
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("automations", "0010_rule_message_trigger"),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
