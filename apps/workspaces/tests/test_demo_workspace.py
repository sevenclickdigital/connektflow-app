"""A demo brand's accounts exist only in our database: nothing may call a platform for them.

They carry no tokens, so a health check, an inbox poll or a publish would fail
and flip them to "reconnect", which is exactly what the showcase must not show.
"""

from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.composer.models import PlatformPost, Post
from apps.inbox.tasks import InboxSyncEngine
from apps.publisher.engine import PublishEngine
from apps.social_accounts.error_messages import PUBLISH_WORKSPACE_DEMO_MESSAGE
from apps.social_accounts.models import SocialAccount
from apps.social_accounts.tasks import check_social_account_health, schedule_all_health_checks
from apps.workspaces.models import Workspace


def _account(workspace, name):
    return SocialAccount.objects.create(
        workspace=workspace,
        platform="facebook",
        account_platform_id=f"page-{name}",
        account_name=name,
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )


@pytest.fixture
def demo(organization):
    workspace = Workspace.objects.create(name="Demo", organization=organization, is_demo=True)
    return _account(workspace, "demo")


@pytest.fixture
def live(organization):
    workspace = Workspace.objects.create(name="Real", organization=organization)
    return _account(workspace, "real")


@pytest.mark.django_db
def test_live_leaves_out_the_accounts_of_a_demo_brand(demo, live):
    assert list(SocialAccount.objects.live()) == [live]


@pytest.mark.django_db
def test_health_checks_are_scheduled_only_for_real_accounts(demo, live):
    with mock.patch("apps.social_accounts.tasks.check_social_account_health") as check:
        schedule_all_health_checks.task_function()

    check.assert_called_once_with(str(live.id))


@pytest.mark.django_db
def test_a_health_check_of_a_demo_account_reaches_no_platform_and_keeps_it_connected(demo):
    with mock.patch("providers.get_provider") as get_provider:
        check_social_account_health.task_function(str(demo.id))

    get_provider.assert_not_called()
    demo.refresh_from_db()
    assert demo.connection_status == SocialAccount.ConnectionStatus.CONNECTED


@pytest.mark.django_db
def test_the_inbox_poll_skips_demo_accounts(demo):
    with mock.patch("apps.inbox.tasks.get_provider") as get_provider:
        InboxSyncEngine().sync_all()

    get_provider.assert_not_called()


@pytest.mark.django_db
def test_a_due_post_of_a_demo_brand_fails_visibly_without_reaching_the_platform(demo, user):
    post = Post.objects.create(workspace=demo.workspace, caption="demo", author=user)
    platform_post = PlatformPost.objects.create(
        post=post,
        social_account=demo,
        status=PlatformPost.Status.PUBLISHING,
        scheduled_at=timezone.now() - timedelta(minutes=1),
    )

    with mock.patch("apps.publisher.engine._provider_and_access_token") as reach_platform:
        result = PublishEngine()._publish_platform_post(platform_post)

    reach_platform.assert_not_called()
    assert result["success"] is False
    platform_post.refresh_from_db()
    assert platform_post.status == PlatformPost.Status.FAILED
    assert platform_post.publish_error == PUBLISH_WORKSPACE_DEMO_MESSAGE
