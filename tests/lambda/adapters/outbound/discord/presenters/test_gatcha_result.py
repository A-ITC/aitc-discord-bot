"""Tests for lambda/adapters/outbound/discord/presenters/gatcha_result.py."""

import unittest
from adapters.shared.discord.component_type import ComponentType as C
from adapters.outbound.discord.models import original_post
from adapters.outbound.discord.presenters.gatcha_result import (
    build_gatcha_result_payload,
)
from tests.support.gatcha import AUTHOR, ORIGINAL_URL
from datetime import datetime
from domain.errors import TooLarge
from tests.support.gatcha_components_v2 import attachment, message


class GatchaProtocolTests(unittest.TestCase):
    def test_components_follow_source_body_media_files_time_profile_order(self):
        message = {
            "author": {
                "id": AUTHOR,
                "username": "alice",
                "global_name": "Alice *作品*",
            },
            "content": "作品 @everyone",
            "timestamp": "2026-01-01T00:00:00Z",
            "attachments": [
                {
                    "filename": "image.png",
                    "url": "https://cdn.discordapp.com/attachments/333333333333333333/444444444444444444/image.png",
                    "content_type": "image/png",
                }
            ],
        }
        files = [{"filename": "audio.mp3", "spoiler": False}]
        result = build_gatcha_result_payload(
            original_post(message),
            "https://a-i-t-c.com",
            "alice",
            source_url=ORIGINAL_URL,
            files=files,
        )
        self.assertEqual(result["flags"], 32768)
        self.assertEqual(result["allowed_mentions"], {"parse": []})
        parts = result["components"][0]["components"]
        self.assertIs(result["components"][0]["type"], C.CONTAINER)
        self.assertEqual(
            [part["type"] for part in parts],
            [
                C.SECTION,
                C.SEPARATOR,
                C.TEXT_DISPLAY,
                C.MEDIA_GALLERY,
                C.FILE,
                C.TEXT_DISPLAY,
                C.SEPARATOR,
                C.SECTION,
            ],
        )
        self.assertEqual(
            parts[0]["components"][0]["content"],
            f"# ✉️ AITC 作品ランダムガチャ 🎲\n🎲ガチャ結果\nAlice \\*作品\\*さん (<@{AUTHOR}>) からの投稿\n{ORIGINAL_URL}",
        )
        self.assertIs(parts[0]["accessory"]["type"], C.THUMBNAIL)
        self.assertTrue(parts[-1]["accessory"]["url"].endswith("profile?id=alice"))
        self.assertEqual(parts[2]["content"], message["content"])
        self.assertEqual(
            parts[3]["items"][0]["media"]["url"], message["attachments"][0]["url"]
        )
        self.assertEqual(parts[4]["file"]["url"], "attachment://audio.mp3")
        self.assertIn("元の投稿日時", parts[5]["content"])

    def test_unmapped_author_has_no_empty_separator_or_profile_section(self):
        message = {
            "author": {"id": AUTHOR, "username": "alice"},
            "timestamp": "2026-01-01T00:00:00Z",
        }
        result = build_gatcha_result_payload(
            original_post(message), "https://a-i-t-c.com", None, source_url=ORIGINAL_URL
        )
        self.assertEqual(len(result["components"][0]["components"]), 3)


class GatchaResultPresenterTests(unittest.TestCase):
    def test_layout_uses_cdn_gallery_then_files_then_original_time(self):
        image, video = attachment(), attachment("SPOILER_clip.mp4", "video/mp4")
        files = [
            {"filename": "2-manual.pdf", "spoiler": False},
            {"filename": "3-song.mp3", "spoiler": True},
        ]
        original = message(attachments=(image, video))
        result = build_gatcha_result_payload(
            original_post(original),
            "https://example.com",
            "alice",
            source_url=ORIGINAL_URL,
            files=files,
        )
        parts = result["components"][0]["components"]
        self.assertEqual(
            [part["type"] for part in parts],
            [
                C.SECTION,
                C.SEPARATOR,
                C.TEXT_DISPLAY,
                C.MEDIA_GALLERY,
                C.FILE,
                C.FILE,
                C.TEXT_DISPLAY,
                C.SEPARATOR,
                C.SECTION,
            ],
        )
        self.assertTrue(parts[0]["components"][0]["content"].endswith(ORIGINAL_URL))
        self.assertTrue(parts[1]["divider"])
        self.assertEqual(parts[2]["content"], original["content"])
        self.assertEqual(
            parts[3]["items"],
            [
                {"media": {"url": image["url"]}, "spoiler": False},
                {"media": {"url": video["url"]}, "spoiler": True},
            ],
        )
        self.assertEqual(parts[4]["file"]["url"], "attachment://2-manual.pdf")
        self.assertTrue(parts[5]["spoiler"])
        stamp = int(datetime.fromisoformat(original["timestamp"]).timestamp())
        self.assertEqual(parts[6]["content"], f"-# 元の投稿日時：<t:{stamp}:f>")
        self.assertEqual(result["allowed_mentions"], {"parse": []})
        self.assertNotIn("message_reference", result)
        self.assertNotIn("content", result)
        self.assertNotIn("embeds", result)

    def test_text_only_post_has_no_empty_gallery_or_file_components(self):
        parts = build_gatcha_result_payload(
            original_post(message()),
            "https://example.com",
            None,
            source_url=ORIGINAL_URL,
        )["components"][0]["components"]
        self.assertEqual(
            [part["type"] for part in parts],
            [C.SECTION, C.SEPARATOR, C.TEXT_DISPLAY, C.TEXT_DISPLAY],
        )

    def test_attachments_only_post_has_no_empty_body(self):
        parts = build_gatcha_result_payload(
            original_post(message(content="", attachments=(attachment(),))),
            "https://example.com",
            None,
            source_url=ORIGINAL_URL,
        )["components"][0]["components"]
        self.assertEqual(
            [part["type"] for part in parts],
            [C.SECTION, C.SEPARATOR, C.MEDIA_GALLERY, C.TEXT_DISPLAY],
        )

    def test_timezone_offsets_describe_the_same_source_instant(self):
        results = [
            build_gatcha_result_payload(
                original_post(message(timestamp=stamp)),
                "https://example.com",
                None,
                source_url=ORIGINAL_URL,
            )["components"][0]["components"][-1]["content"]
            for stamp in ("2026-12-08T01:23:45+09:00", "2026-12-07T16:23:45Z")
        ]
        self.assertEqual(results[0], results[1])
        with self.assertRaises(ValueError):
            original_post(message(timestamp="2026-12-08T01:23:45"))

    def test_text_budget_includes_attribution_timestamp_and_profile(self):
        result = build_gatcha_result_payload(
            original_post(message(content="")),
            "https://example.com",
            "alice",
            source_url=ORIGINAL_URL,
        )
        parts = result["components"][0]["components"]
        overhead = (
            len(parts[0]["components"][0]["content"])
            + len(parts[-1]["components"][0]["content"])
            + len(parts[-3]["content"])
        )
        body = "あ" * (4000 - overhead)
        result = build_gatcha_result_payload(
            original_post(message(content=body)),
            "https://example.com",
            "alice",
            source_url=ORIGINAL_URL,
        )
        self.assertEqual(result["components"][0]["components"][2]["content"], body)
        with self.assertRaises(TooLarge):
            build_gatcha_result_payload(
                original_post(message(content=body + "あ")),
                "https://example.com",
                "alice",
                source_url=ORIGINAL_URL,
            )

    def test_gallery_limit_and_mime_fallback(self):
        original = original_post(
            message(attachments=[attachment(f"{i}.png") for i in range(10)])
        )
        result = build_gatcha_result_payload(
            original, "https://example.com", None, source_url=ORIGINAL_URL
        )
        self.assertEqual(len(result["components"][0]["components"][3]["items"]), 10)
        with self.assertRaises(TooLarge):
            original_post(message(attachments=[attachment() for _ in range(11)]))
        for name, expected in (
            ("picture.webp", True),
            ("movie.mp4", True),
            ("song.mp3", False),
            ("manual.pdf", False),
        ):
            with self.subTest(name=name):
                post = original_post(message(attachments=[attachment(name, None)]))
                self.assertIs(post.attachments[0].is_gallery, expected)


class AuthorDisplayTests(unittest.TestCase):
    def test_author_name_prefers_guild_nickname_then_global_name_then_username(self):
        for nickname, global_name, expected in (
            ("名前*作品*", "全体表示名", "名前\\*作品\\*"),
            (None, "全体表示名", "全体表示名"),
            ("", "全体表示名", "全体表示名"),
            (None, None, "alice"),
        ):
            with self.subTest(nickname=nickname, global_name=global_name):
                message = {
                    "author": {
                        "id": AUTHOR,
                        "username": "alice",
                        "global_name": global_name,
                    },
                    "content": "作品",
                    "timestamp": "2026-01-01T00:00:00Z",
                }
                result = build_gatcha_result_payload(
                    original_post(message),
                    "https://a-i-t-c.com",
                    None,
                    source_url=ORIGINAL_URL,
                    nickname=nickname,
                )
                heading = result["components"][0]["components"][0]["components"][0][
                    "content"
                ]
                self.assertEqual(heading.splitlines()[1], "🎲ガチャ結果")
                self.assertEqual(
                    heading.splitlines()[2], f"{expected}さん (<@{AUTHOR}>) からの投稿"
                )
                self.assertEqual(result["allowed_mentions"], {"parse": []})
