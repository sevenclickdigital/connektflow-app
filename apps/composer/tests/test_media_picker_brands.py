"""Another brand's gallery in the media picker.

The picker's brand select puts a sibling brand's gallery on screen (``from``)
and copies what is picked there into the brand being worked on
(``media_picker_copy``). The brand named in a request is an id off a query
string or a form: these pin that it has to be one of the member's own brands in
the same organization, for both the reading and the copying, and that the copy
is a file of the brand being worked on, counted against its disk.

Asserts on HTTP status, database state and context only. No assertion on any
rendered sentence: the project defaults to pt-BR and copy is not a contract.
"""

from __future__ import annotations

from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.billing import services
from apps.billing.models import WorkspaceSubscription
from apps.media_library import storage
from apps.media_library.models import MediaAsset
from apps.media_library.services import system_folder
from apps.members.models import WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace

from .test_upload_storage_quota import PNG_BYTES, TEMP_MEDIA_ROOT, UploadQuotaTestCase


@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT)
class PickerBrandsTestCase(UploadQuotaTestCase):
    def setUp(self):
        super().setUp()
        self._give_headroom()
        self.sibling = Workspace.objects.create(organization=self.org, name="Sibling")
        WorkspaceMembership.objects.create(
            user=self.user,
            workspace=self.sibling,
            workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER,
        )

    def _stored(self, workspace, filename="logo.png", **kwargs):
        """A processed image of ``workspace`` whose bytes are really in the storage."""
        asset = MediaAsset(
            organization=workspace.organization if workspace else self.org,
            workspace=workspace,
            filename=filename,
            media_type=MediaAsset.MediaType.IMAGE,
            mime_type="image/png",
            file_size=len(PNG_BYTES),
            width=1,
            height=1,
            **{"processing_status": MediaAsset.ProcessingStatus.COMPLETED, **kwargs},
        )
        asset.file.save(filename, ContentFile(PNG_BYTES), save=False)
        asset.thumbnail.save(f"thumb_{asset.id}.jpg", ContentFile(b"thumbnail"), save=False)
        asset.save()
        return asset

    def _foreign_workspace(self, *, member=True):
        """A brand of another organization (two organizations are two customers)."""
        other_org = Organization.objects.create(name="Other Org")
        foreign = Workspace.objects.create(organization=other_org, name="Foreign")
        if member:
            WorkspaceMembership.objects.create(
                user=self.user,
                workspace=foreign,
                workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
            )
        return foreign

    def _as_viewer(self):
        """The same brands seen by a member who may not add files to this one."""
        viewer = User.objects.create_user(
            email="viewer@example.com", password="testpass123", tos_accepted_at=timezone.now()
        )
        for workspace in (self.workspace, self.sibling):
            WorkspaceMembership.objects.create(
                user=viewer,
                workspace=workspace,
                workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER,
            )
        self.client.force_login(viewer)


class PickerShowsAnotherBrandTests(PickerBrandsTestCase):
    def _open(self, **params):
        url = reverse("composer:media_picker", kwargs={"workspace_id": self.workspace.id})
        return self.client.get(url, {"folder": "", **params})

    def test_without_from_the_gallery_is_the_brands_own(self):
        mine = self._stored(self.workspace)
        self._stored(self.sibling)

        response = self._open()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["gallery"], self.workspace)
        self.assertEqual([a.id for a in response.context["page"].object_list], [mine.id])
        self.assertEqual({w.id for w in response.context["gallery_workspaces"]}, {self.workspace.id, self.sibling.id})

    def test_from_shows_the_sibling_brands_files_and_folders(self):
        self._stored(self.workspace)
        theirs = self._stored(self.sibling)

        response = self._open(**{"from": str(self.sibling.id)})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["gallery"], self.sibling)
        # The window stays this brand's: what is inserted lands here.
        self.assertEqual(response.context["workspace"], self.workspace)
        self.assertEqual([a.id for a in response.context["page"].object_list], [theirs.id])
        self.assertTrue(all(f.workspace_id == self.sibling.id for f in response.context["folders"]))
        self.assertFalse(response.context["stock_photos"])

    def test_the_grid_alone_follows_the_brand_on_screen(self):
        theirs = self._stored(self.sibling)
        url = reverse("composer:media_picker", kwargs={"workspace_id": self.workspace.id})

        response = self.client.get(url, {"from": str(self.sibling.id)}, HTTP_HX_TARGET="picker-asset-grid")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([a.id for a in response.context["page"].object_list], [theirs.id])

    def test_a_brand_of_another_organization_is_refused_even_to_its_member(self):
        foreign = self._foreign_workspace(member=True)
        self._stored(foreign)

        response = self._open(**{"from": str(foreign.id)})

        self.assertEqual(response.status_code, 404)

    def test_a_brand_the_user_is_not_a_member_of_is_refused(self):
        stranger = Workspace.objects.create(organization=self.org, name="Not mine")
        self._stored(stranger)

        response = self._open(**{"from": str(stranger.id)})

        self.assertEqual(response.status_code, 404)

    def test_a_malformed_brand_id_is_a_404(self):
        self.assertEqual(self._open(**{"from": "not-a-uuid"}).status_code, 404)

    def test_a_member_who_cannot_add_files_here_gets_no_other_gallery(self):
        self._as_viewer()

        own = self._open()
        other = self._open(**{"from": str(self.sibling.id)})

        self.assertEqual(own.context["gallery_workspaces"], [])
        self.assertEqual(other.status_code, 404)

    def test_the_audio_picker_keeps_to_the_brands_own_audios(self):
        url = reverse("automations:flow_audio_picker", kwargs={"workspace_id": self.workspace.id})

        own = self.client.get(url)
        other = self.client.get(url, {"from": str(self.sibling.id)})

        self.assertEqual(own.status_code, 200)
        self.assertEqual(own.context["gallery_workspaces"], [])
        self.assertEqual(other.status_code, 404)


class PickerCopyTests(PickerBrandsTestCase):
    def _copy(self, source, *assets):
        url = reverse("composer:media_picker_copy", kwargs={"workspace_id": self.workspace.id})
        return self.client.post(url, {"from": str(source.id), "media_asset_ids": [str(a.id) for a in assets]})

    def test_the_copy_is_a_file_of_this_brand_with_the_same_bytes(self):
        theirs = self._stored(self.sibling, alt_text="The logo", tags=["brand"])

        response = self._copy(self.sibling, theirs)

        self.assertEqual(response.status_code, 200)
        [described] = response.json()["assets"]
        copy = MediaAsset.objects.get(id=described["asset_id"])
        self.assertEqual(described["source_id"], str(theirs.id))
        self.assertEqual((copy.workspace, copy.organization), (self.workspace, self.org))
        self.assertEqual(copy.folder, system_folder(self.workspace, "posts"))
        self.assertEqual(copy.uploaded_by, self.user)
        self.assertIsNone(copy.original)
        self.assertEqual((copy.filename, copy.alt_text, copy.tags), ("logo.png", "The logo", ["brand"]))
        self.assertEqual((copy.width, copy.height, copy.file_size), (1, 1, len(PNG_BYTES)))
        self.assertEqual(copy.processing_status, MediaAsset.ProcessingStatus.COMPLETED)
        # A second object in the storage: deleting either leaves the other.
        self.assertNotEqual(copy.file.name, theirs.file.name)
        self.assertNotEqual(copy.thumbnail.name, theirs.thumbnail.name)
        with copy.file.open("rb") as stored:
            self.assertEqual(stored.read(), PNG_BYTES)
        with copy.thumbnail.open("rb") as stored:
            self.assertEqual(stored.read(), b"thumbnail")
        # The source stays where it was.
        theirs.refresh_from_db()
        self.assertEqual(theirs.workspace, self.sibling)

    def test_a_file_still_being_processed_has_its_copy_processed_on_its_own(self):
        theirs = self._stored(self.sibling, processing_status=MediaAsset.ProcessingStatus.PENDING)

        with mock.patch("apps.media_library.tasks.process_media_asset") as process:
            response = self._copy(self.sibling, theirs)

        copy = MediaAsset.objects.get(id=response.json()["assets"][0]["asset_id"])
        self.assertEqual(copy.processing_status, MediaAsset.ProcessingStatus.PENDING)
        # The thumbnail is the processing's to make, on the copy's own file.
        self.assertFalse(copy.thumbnail)
        process.assert_called_once_with(str(copy.id))

    def test_the_copies_come_back_in_the_order_picked(self):
        first = self._stored(self.sibling, filename="first.png")
        second = self._stored(self.sibling, filename="second.png")

        response = self._copy(self.sibling, second, first)

        self.assertEqual([a["source_id"] for a in response.json()["assets"]], [str(second.id), str(first.id)])
        self.assertEqual([a["filename"] for a in response.json()["assets"]], ["second.png", "first.png"])

    def test_a_shared_file_is_handed_back_without_a_copy(self):
        shared = self._stored(None, filename="shared.png")

        response = self._copy(self.sibling, shared)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["assets"][0]["asset_id"], str(shared.id))
        self.assertEqual(self._asset_count(), 0)

    def test_a_file_that_is_not_in_the_named_gallery_falls_out(self):
        foreign = self._foreign_workspace(member=True)
        not_theirs = self._stored(foreign)

        response = self._copy(self.sibling, not_theirs)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self._asset_count(), 0)

    def test_a_brand_of_another_organization_is_refused_even_to_its_member(self):
        foreign = self._foreign_workspace(member=True)
        theirs = self._stored(foreign)

        response = self._copy(foreign, theirs)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self._asset_count(), 0)

    def test_a_brand_the_user_is_not_a_member_of_is_refused(self):
        stranger = Workspace.objects.create(organization=self.org, name="Not mine")
        theirs = self._stored(stranger)

        response = self._copy(stranger, theirs)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self._asset_count(), 0)

    def test_a_member_who_cannot_add_files_here_is_refused(self):
        theirs = self._stored(self.sibling)
        self._as_viewer()

        response = self._copy(self.sibling, theirs)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(self._asset_count(), 0)

    def test_a_full_disk_refuses_the_whole_selection(self):
        first = self._stored(self.sibling, filename="first.png")
        second = self._stored(self.sibling, filename="second.png")
        # Room for one of the two files, not for both.
        self._subscribe(len(PNG_BYTES) + 1)

        response = self._copy(self.sibling, first, second)

        self.assertEqual(response.status_code, 413)
        self.assertEqual(self._asset_count(), 0)

    def test_shared_files_alone_are_not_weighed_against_the_disk(self):
        shared = self._stored(None, filename="shared.png")
        # A brand already over what it contracted: a shared file stores nothing here.
        self._subscribe(1000)
        self._fill(2000)

        response = self._copy(self.sibling, shared)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["assets"][0]["asset_id"], str(shared.id))

    def test_a_file_that_cannot_be_copied_leaves_nothing_of_the_selection(self):
        first = self._stored(self.sibling, filename="first.png")
        second = self._stored(self.sibling, filename="second.png")
        copy_object = storage.copy_object
        stored = []

        def refusing_the_second_file(source_key, dest_key):
            if source_key == second.file.name:
                raise OSError("storage gone")
            stored.append(copy_object(source_key, dest_key))
            return stored[-1]

        with (
            mock.patch.object(storage, "copy_object", side_effect=refusing_the_second_file),
            self.assertRaises(OSError),
        ):
            self._copy(self.sibling, first, second)

        self.assertEqual(self._asset_count(), 0)
        # The first file and its thumbnail were stored, and went away with the rest.
        self.assertEqual(len(stored), 2)
        self.assertFalse([name for name in stored if default_storage.exists(name)])
        self.assertTrue(default_storage.exists(first.file.name))


@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT, BILLING_REQUIRE_SUBSCRIPTION=True)
class PickerLockedBrandTests(PickerBrandsTestCase):
    """A brand the subscription lock keeps closed is not read through another brand's window."""

    def _open(self, **params):
        url = reverse("composer:media_picker", kwargs={"workspace_id": self.workspace.id})
        return self.client.get(url, {"folder": "", **params})

    def _put_in_use(self, workspace):
        subscription = services.ensure_subscription(workspace)
        subscription.status = WorkspaceSubscription.Status.ACTIVE
        subscription.save(update_fields=["status", "updated_at"])

    def test_a_locked_brand_is_neither_offered_nor_shown(self):
        self._stored(self.sibling)

        own = self._open()
        other = self._open(**{"from": str(self.sibling.id)})

        self.assertEqual(own.status_code, 200)
        self.assertEqual(own.context["gallery_workspaces"], [])
        self.assertEqual(other.status_code, 404)

    def test_a_locked_brand_is_not_copied_from(self):
        theirs = self._stored(self.sibling)
        url = reverse("composer:media_picker_copy", kwargs={"workspace_id": self.workspace.id})

        response = self.client.post(url, {"from": str(self.sibling.id), "media_asset_ids": [str(theirs.id)]})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self._asset_count(), 0)

    def test_a_brand_in_use_is_offered_and_shown(self):
        theirs = self._stored(self.sibling)
        self._put_in_use(self.sibling)

        own = self._open()
        other = self._open(**{"from": str(self.sibling.id)})

        self.assertEqual({w.id for w in own.context["gallery_workspaces"]}, {self.workspace.id, self.sibling.id})
        self.assertEqual([a.id for a in other.context["page"].object_list], [theirs.id])
