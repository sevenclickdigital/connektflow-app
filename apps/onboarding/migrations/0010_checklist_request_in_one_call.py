"""The ready-made request that creates a task with its production checklist
named a second action for the checklist. A task takes its checklists in
create_task itself, so the sentence says that instead.

Only the sentence as it was seeded is rewritten: a request the operator
reworded is theirs.
"""

from django.db import migrations

SEEDED = "e adicione com add_task_checklist uma checklist com os passos:"
IN_ONE_CALL = "e inclua na mesma chamada, em checklists, uma checklist com os passos:"


def _reword(apps, old, new):
    AgentPrompt = apps.get_model("onboarding", "AgentPrompt")
    for prompt in AgentPrompt.objects.filter(body__contains=old):
        prompt.body = prompt.body.replace(old, new)
        prompt.save(update_fields=["body"])


def forwards(apps, schema_editor):
    _reword(apps, SEEDED, IN_ONE_CALL)


def backwards(apps, schema_editor):
    _reword(apps, IN_ONE_CALL, SEEDED)


class Migration(migrations.Migration):
    dependencies = [
        ("onboarding", "0009_page_help_video_automation_activity"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
