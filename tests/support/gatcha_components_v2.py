"""Shared fixtures for gatcha components v2 tests."""

from email import policy
from email.parser import BytesParser
import json
import unittest
import tests.support.gatcha as fixtures
from tests.support.gatcha import add_work, AUTHOR, CHANNEL


CDN = f"https://cdn.discordapp.com/attachments/{CHANNEL}/444444444444444444/"


def attachment(name="image.png", media_type="image/png", *, size=100, **extra):
    return {
        "filename": name,
        "content_type": media_type,
        "url": CDN + name,
        "size": size,
        **extra,
    }


def message(
    *, attachments=(), content="作品本文 @everyone <@555555555555555555>", **extra
):
    return {
        "id": "444444444444444444",
        "channel_id": CHANNEL,
        "author": {"id": AUTHOR, "username": "alice"},
        "timestamp": "2026-12-08T01:23:45+09:00",
        "content": content,
        "attachments": list(attachments),
        **extra,
    }


def decode_request(headers, body):
    if headers["Content-Type"] == "application/json":
        return json.loads(body), []
    parsed = BytesParser(policy=policy.default).parsebytes(
        (
            "MIME-Version: 1.0\r\nContent-Type: " + headers["Content-Type"] + "\r\n\r\n"
        ).encode()
        + body
    )
    parts = list(parsed.iter_parts())
    return json.loads(parts[0].get_payload(decode=True)), parts[1:]


class DeliveryFixture(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.DeliveryFixture()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.service, self.discord = self.fixture.service, self.fixture.discord
        self.selected = add_work(self.fixture.store)
