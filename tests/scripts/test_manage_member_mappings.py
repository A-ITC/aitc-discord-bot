"""Tests for scripts/manage-member-mappings.py."""

import contextlib
import io
from unittest.mock import patch
from botocore.exceptions import MissingDependencyException
from adapters.outbound.dynamodb.member_mapping_repository import MemberMappingRepository
from domain.value_objects.member_mapping import MemberMapping
from tests.support.fake_dynamodb import MemoryTable
from tests.support.member_mappings import manager, DISCORD_ID, MappingImportFixture


class MappingImportTests(MappingImportFixture):
    def test_web_member_csv_can_supply_id_and_empty_discord_ids_are_skipped(self):
        self.write(f"id,name,discordId\nalice,Alice,{DISCORD_ID}\nbob,Bob,\n")
        self.assertEqual(
            manager.read_mappings(self.csv), [MemberMapping(DISCORD_ID, "alice")]
        )

    def test_csv_expands_both_discord_ids_and_supports_secondary_id_only(self):
        self.write(
            "memberId,ignore,discordId,discordId2\n"
            f"alice,false,{DISCORD_ID},555555555555555556\n"
            "bob,,,555555555555555557\n"
            "no-discord,false,,\n"
        )
        self.assertEqual(
            manager.read_mappings(self.csv),
            [
                MemberMapping(DISCORD_ID, "alice"),
                MemberMapping("555555555555555556", "alice"),
                MemberMapping("555555555555555557", "bob"),
            ],
        )

    def test_ignored_rows_skip_validation_and_duplicate_detection_for_both_ids(self):
        self.write(
            "memberId,ignore,discordId,discordId2\n"
            ",true,bad-id,invalid\n"
            f"ignored, TRUE ,{DISCORD_ID},555555555555555556\n"
            f"alice,false,{DISCORD_ID},555555555555555556\n"
        )
        self.assertEqual(
            manager.read_mappings(self.csv),
            [
                MemberMapping(DISCORD_ID, "alice"),
                MemberMapping("555555555555555556", "alice"),
            ],
        )

    def test_invalid_or_duplicate_csv_is_fully_rejected_before_creating_aws_clients(
        self,
    ):
        for content in (
            "memberId\nalice\n",
            "memberId,discordId\nalice,\n",
            f"memberId,discordId\nalice,{DISCORD_ID}\nbob,{DISCORD_ID}\n",
            f"memberId,discordId\nalice,{DISCORD_ID}\nbob,bad-id\n",
            "memberId,discordId\nmissing,123,extra\n",
            f"memberId,ignore,discordId,discordId2\nalice,false,{DISCORD_ID},bad-id\n",
            f"memberId,ignore,discordId,discordId2\nalice,false,{DISCORD_ID},{DISCORD_ID}\n",
            f"memberId,ignore,discordId,discordId2\nalice,false,,{DISCORD_ID}\nbob,false,{DISCORD_ID},\n",
            f"memberId,ignore,discordId,discordId2\nalice,true,{DISCORD_ID},\n",
        ):
            self.write(content)
            with (
                self.subTest(content=content),
                patch("boto3.Session") as session,
                self.assertRaises(ValueError),
            ):
                manager.main(self.arguments() + ["--apply"])
            session.assert_not_called()

    def test_preview_never_creates_a_client_or_writes_and_apply_upserts_each_valid_mapping(
        self,
    ):
        self.write(
            f"memberId,ignore,discordId,discordId2\nalice,false,{DISCORD_ID},555555555555555556\n"
            "ignored,true,555555555555555557,555555555555555558\n"
        )
        with (
            patch("boto3.Session") as session,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            manager.main(self.arguments())
        session.assert_not_called()
        table = MemoryTable()
        session.return_value.resource.return_value.Table.return_value = table
        with patch("boto3.Session", session), contextlib.redirect_stdout(io.StringIO()):
            manager.main(self.arguments() + ["--apply"])
        self.assertEqual(
            MemberMappingRepository(table=table).resolve(DISCORD_ID), "alice"
        )
        self.assertEqual(
            MemberMappingRepository(table=table).resolve("555555555555555556"), "alice"
        )
        self.assertIsNone(
            MemberMappingRepository(table=table).resolve("555555555555555557")
        )
        self.assertIsNone(
            MemberMappingRepository(table=table).resolve("555555555555555558")
        )

    def test_explicit_delete_uses_the_same_repository_and_is_previewed_by_default(self):
        table = MemoryTable()
        repository = MemberMappingRepository(table=table)
        repository.save(MemberMapping(DISCORD_ID, "alice"))
        arguments = [
            "--delete-discord-id",
            DISCORD_ID,
            "--table-name",
            "master",
            "--profile",
            "test",
            "--region",
            "ap-northeast-1",
        ]
        with (
            patch("boto3.Session") as session,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            manager.main(arguments)
            session.assert_not_called()
            self.assertEqual(repository.resolve(DISCORD_ID), "alice")
            session.return_value.resource.return_value.Table.return_value = table
            manager.main(arguments + ["--apply"])
        self.assertIsNone(repository.resolve(DISCORD_ID))

    def test_missing_login_dependency_explains_how_to_run_without_echoing_exception_details(
        self,
    ):
        self.write(f"memberId,ignore,discordId,discordId2\nalice,false,{DISCORD_ID},\n")
        error = io.StringIO()
        with (
            patch(
                "boto3.Session",
                side_effect=MissingDependencyException(
                    msg="private-credential-details"
                ),
            ),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(error),
        ):
            self.assertEqual(manager.cli(self.arguments() + ["--apply"]), 1)
        self.assertIn("AWS CRT (awscrt)", error.getvalue())
        self.assertIn("uv run", error.getvalue())
        self.assertIn("boto3[crt]", error.getvalue())
        self.assertNotIn("private-credential-details", error.getvalue())
