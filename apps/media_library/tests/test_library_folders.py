"""The library page and its folder endpoints: header, current folder, the folders it opens on, folder errors as toasts."""

import json

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.media_library.models import MediaAsset, MediaFolder
from apps.media_library.services import SYSTEM_FOLDERS, system_folder
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace


class LibraryFolderTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="owner@example.com",
            password="testpass123",
            tos_accepted_at=timezone.now(),
        )
        self.org = Organization.objects.create(name="Org")
        self.workspace = Workspace.objects.create(organization=self.org, name="WS")
        OrgMembership.objects.create(user=self.user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.user,
            workspace=self.workspace,
            workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
        )
        self.folder = MediaFolder.objects.create(organization=self.org, workspace=self.workspace, name="Campanha's")
        self.client.force_login(self.user)
        self.index_url = reverse("media_library:index", kwargs={"workspace_id": self.workspace.id})
        self.create_url = reverse("media_library:folder_create", kwargs={"workspace_id": self.workspace.id})

    def test_page_has_header_and_names_the_open_folder(self):
        response = self.client.get(self.index_url, {"folder": str(self.folder.id)})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="page-header"')
        self.assertContains(response, "ml-new-folder")
        self.assertContains(response, "Campanha&#x27;s")

    def test_folder_name_is_escaped_inside_the_alpine_expression(self):
        response = self.client.get(self.index_url)
        self.assertContains(response, "folderDeleteName = 'Campanha\\u0027s'")

    def test_open_folder_of_another_workspace_is_not_named(self):
        other_ws = Workspace.objects.create(organization=self.org, name="Other")
        foreign = MediaFolder.objects.create(organization=self.org, workspace=other_ws, name="Secret folder")
        response = self.client.get(self.index_url, {"folder": str(foreign.id)})
        self.assertNotContains(response, "Secret folder")

    def test_duplicate_folder_shows_an_error_toast(self):
        response = self.client.post(self.create_url, {"name": "Campanha's"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 204)
        toast = json.loads(response["HX-Trigger"])["showToast"]
        self.assertEqual(toast["tone"], "error")
        self.assertEqual(MediaFolder.objects.filter(workspace=self.workspace).count(), 1)

    def test_blank_folder_name_shows_an_error_toast(self):
        response = self.client.post(self.create_url, {"name": "  "}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(json.loads(response["HX-Trigger"])["showToast"]["tone"], "error")

    def test_new_folder_is_listed(self):
        response = self.client.post(self.create_url, {"name": "Lançamentos"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Lançamentos")

    def _asset(self, name, folder=None, workspace=None):
        return MediaAsset.objects.create(
            organization=self.org,
            workspace=workspace or self.workspace,
            uploaded_by=self.user,
            folder=folder,
            file=f"media_library/{name}",
            filename=name,
            media_type="image",
            mime_type="image/png",
        )

    def _system_names(self):
        return set(
            MediaFolder.objects.filter(workspace=self.workspace, parent_folder__isnull=True)
            .exclude(pk=self.folder.pk)
            .values_list("name", flat=True)
        )

    def test_opening_the_library_creates_every_system_folder_once(self):
        self.client.get(self.index_url)
        self.client.get(self.index_url)
        self.assertEqual(self._system_names(), {"Posts", "Tarefas", "Marca", "Áudio", "Link da bio"})
        self.assertEqual(MediaFolder.objects.filter(workspace=self.workspace).count(), 1 + len(SYSTEM_FOLDERS))

    def test_the_library_opens_on_its_folders_and_the_files_that_are_in_none(self):
        self._asset("inside.png", folder=self.folder)
        self._asset("loose.png")
        other_ws = Workspace.objects.create(organization=self.org, name="Other")
        MediaFolder.objects.create(organization=self.org, workspace=other_ws, name="Secret folder")

        response = self.client.get(self.index_url)

        cards = {folder.name: folder.file_count for folder in response.context["folder_cards"]}
        self.assertEqual(cards["Campanha's"], 1)
        self.assertIn("Posts", cards)
        self.assertNotIn("Secret folder", cards)
        self.assertEqual([asset.filename for asset in response.context["page"].object_list], ["loose.png"])

    def test_all_media_and_a_type_filter_list_files_from_every_folder_without_the_folder_cards(self):
        self._asset("inside.png", folder=self.folder)
        self._asset("loose.png")
        for params in ({"all": "1"}, {"type": "image"}):
            response = self.client.get(self.index_url, params)
            self.assertEqual(response.context["folder_cards"], [])
            self.assertEqual(
                {asset.filename for asset in response.context["page"].object_list}, {"inside.png", "loose.png"}
            )

    def test_a_folder_shows_its_own_folders_and_files(self):
        child = MediaFolder.objects.create(
            organization=self.org, workspace=self.workspace, name="2026", parent_folder=self.folder
        )
        self._asset("inside.png", folder=self.folder)
        self._asset("deeper.png", folder=child)
        response = self.client.get(self.index_url, {"folder": str(self.folder.id)})
        self.assertEqual([folder.name for folder in response.context["folder_cards"]], ["2026"])
        self.assertEqual([asset.filename for asset in response.context["page"].object_list], ["inside.png"])

    def test_a_folder_made_inside_another_is_its_child(self):
        self.client.post(
            self.create_url, {"name": "2026", "parent_folder_id": str(self.folder.id)}, HTTP_HX_REQUEST="true"
        )
        self.assertEqual(MediaFolder.objects.get(name="2026").parent_folder, self.folder)

    def test_the_composer_window_opens_on_posts_and_a_page_can_ask_for_the_whole_library(self):
        posts = system_folder(self.workspace, "posts")
        self._asset("post.png", folder=posts)
        self._asset("loose.png")
        picker = reverse("composer:media_picker", kwargs={"workspace_id": self.workspace.id})
        ideas = reverse("composer:idea_media_picker", kwargs={"workspace_id": self.workspace.id})

        for url in (picker, ideas):
            response = self.client.get(url)
            self.assertEqual(response.context["current_folder"], str(posts.id))
            self.assertEqual([asset.filename for asset in response.context["page"].object_list], ["post.png"])

        response = self.client.get(ideas, {"type": "image", "folder": ""})
        self.assertEqual({asset.filename for asset in response.context["page"].object_list}, {"post.png", "loose.png"})
