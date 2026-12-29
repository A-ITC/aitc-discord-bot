"""コマンドDTOが返信資格情報を公開しないことを検証する。"""

import unittest
from dataclasses import FrozenInstanceError

from application.dto.discord_slash_command_usecase_dto import (
    DiscordSlashCommandUseCaseInput,
    DiscordSlashCommandUseCaseOutput,
    MailCommandRequest,
)
from tests.support.dependency_rules import assert_inward_dependencies


class DiscordSlashCommandUseCaseDtoTests(unittest.TestCase):
    """同期応答を含むDTOから秘密情報が漏れないことを確認する。"""

    def test_input_repr_omits_reply_credentials(self):
        """mail要求を含む入力の表示でTokenを隠す。"""
        request = MailCommandRequest(
            target={
                "id": "interaction",
                "application_id": "application",
                "token": "private-token",
            },
            user_id="user",
            guild_id="guild",
            channel_id="channel",
            open_modal=True,
        )
        self.assertNotIn("private-token", repr(request))
        self.assertNotIn(
            "private-token", repr(DiscordSlashCommandUseCaseInput(request))
        )

    def test_output_repr_omits_response_credentials(self):
        """同期応答に秘密情報があってもDTOの表示に含めない。"""
        output = DiscordSlashCommandUseCaseOutput(
            "job",
            "modal_opened",
            response={
                "token": "private-token",
            },
        )
        self.assertNotIn("private-token", repr(output))

    def test_output_is_immutable(self):
        """呼び出し側が処理結果を上書きできないことを確認する。"""
        output = DiscordSlashCommandUseCaseOutput(
            "job", "incomplete", newly_acknowledged=True
        )
        with self.assertRaises(FrozenInstanceError):
            output.status = "completed"

    def test_imports_only_inward_dependencies(self):
        """入力型がアダプターに依存しないことを確認する。"""
        assert_inward_dependencies(
            self,
            "application/dto/discord_slash_command_usecase_dto.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
