"""A deletion the database refuses changes nothing outside it.

``Organization.hard_delete`` cancels the gateway subscriptions and the screen
drops the scheduled deletion; neither can be undone, so both wait until the
organization is known to go.
"""

from unittest import mock

import pytest
from background_task.models import Task as QueuedTask
from django.db.models import RestrictedError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.billing import services as billing
from apps.members.models import OrgMembership
from apps.organizations.models import Organization
from apps.tasks import services as board
from apps.tasks.models import Task
from apps.workspaces.models import Workspace

pytestmark = pytest.mark.django_db

CANCEL = "apps.billing.gateways.asaas.AsaasClient.cancel_subscription"
SCHEDULED = "apps.organizations.tasks.execute_scheduled_org_deletion"


@pytest.fixture
def owner():
    user = User.objects.create_user(email="owner@example.com", password="x", tos_accepted_at=timezone.now())
    Organization.objects.filter(memberships__user=user).delete()
    return user


@pytest.fixture
def paying(owner):
    """An organization with a subscription at the gateway, which the database refuses to delete."""
    org = Organization.objects.create(name="Paying")
    OrgMembership.objects.create(user=owner, organization=org, org_role=OrgMembership.OrgRole.OWNER)
    brand = Workspace.objects.create(organization=org, name="Paying brand")
    subscription = billing.ensure_subscription(brand)
    subscription.gateway_subscription_id = "sub_123"
    subscription.save(update_fields=["gateway_subscription_id"])
    # A task of another organization's brand left in a column of this one: the
    # column cannot go while the task stays.
    elsewhere = Workspace.objects.create(organization=Organization.objects.create(name="Elsewhere"), name="Elsewhere")
    Task.objects.create(workspace=elsewhere, column=board.ensure_columns(brand)[0], title="Misplaced")
    return org


def test_a_refused_deletion_leaves_the_gateway_subscriptions_alone(paying):
    with (
        mock.patch(CANCEL) as cancel,
        mock.patch("apps.billing.gateways.asaas.AsaasClient.is_configured", True),
        pytest.raises(RestrictedError),
    ):
        paying.hard_delete()

    cancel.assert_not_called()
    assert Organization.objects.filter(pk=paying.pk).exists()


def test_a_refused_immediate_deletion_keeps_the_scheduled_one(client, owner, paying):
    client.force_login(owner)
    url = reverse("organizations:manage", kwargs={"organization_id": paying.id})
    client.post(url, {"action": "delete_organization"})
    scheduled = QueuedTask.objects.filter(task_name=SCHEDULED, task_params__contains=str(paying.id))
    assert scheduled.count() == 1

    with mock.patch(CANCEL), pytest.raises(RestrictedError):
        client.post(url, {"action": "delete_organization_now"})

    assert scheduled.count() == 1
    assert Organization.objects.get(pk=paying.pk).deletion_scheduled_for is not None
