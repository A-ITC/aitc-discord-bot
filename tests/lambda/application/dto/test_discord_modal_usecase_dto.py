"""モーダルDTOの本文と返信資格情報の秘匿を検証する。"""

import unittest

from application.dto.discord_modal_usecase_dto import DiscordModalUseCaseInput
from domain.value_objects.mail import Inquiry, MailCategory
from tests.support.dependency_rules import assert_inward_dependencies


class DiscordModalUseCaseDtoTests(unittest.TestCase):
    """入力の表示と依存方向を確認する。"""

    def test_repr_omits_body_and_reply_credentials(self):
        """問い合わせ本文とTokenをDTOの表示へ含めない。"""
        request = DiscordModalUseCaseInput(
            target={
                "id": "444444444444444444",
                "application_id": "111111111111111111",
                "token": "private-token",
            },
            inquiry=Inquiry(
                "444444444444444444",
                "555555555555555555",
                "送信者",
                "222222222222222222",
                "333333333333333333",
                123456,
                MailCategory.OTHER,
                "秘密の問い合わせ本文",
            ),
        )
        self.assertNotIn("秘密の問い合わせ本文", repr(request))
        self.assertNotIn("private-token", repr(request))

    def test_imports_only_inward_dependencies(self):
        """モーダル入力型がアダプターに依存しないことを確認する。"""
        assert_inward_dependencies(
            self,
            "application/dto/discord_modal_usecase_dto.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
