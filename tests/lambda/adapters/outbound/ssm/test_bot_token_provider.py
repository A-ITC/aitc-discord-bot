"""Tests for lambda/adapters/outbound/ssm/bot_token_provider.py."""

from unittest.mock import Mock, patch
import os
import unittest
from adapters.outbound.ssm.bot_token_provider import bot_token


class BotTokenProviderTests(unittest.TestCase):
    def test_invalid_bot_tokens_are_rejected_before_http(self):
        secret = "synthetic-bot-token"
        for token in (
            secret + "\n",
            secret + "\r",
            secret + " ",
            secret + "日本語",
            "",
            None,
            123,
        ):
            session = Mock()
            session.client.return_value.get_parameter.return_value = {
                "Parameter": {"Type": "SecureString", "Value": token}
            }
            with (
                patch.dict(os.environ, BOT_TOKEN_PARAMETER_NAME="/test/bot-token"),
                self.assertRaises(ValueError) as caught,
            ):
                bot_token(session)
            self.assertNotIn(secret, str(caught.exception))
        session.client.return_value.get_parameter.return_value["Parameter"]["Value"] = (
            secret
        )
        with patch.dict(os.environ, BOT_TOKEN_PARAMETER_NAME="/test/bot-token"):
            self.assertEqual(bot_token(session), secret)
