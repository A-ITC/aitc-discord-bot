import unittest
import json
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from adapters.outbound.discord.presenters.zako_result import (
    build_zako_result_payload,
    prepare_zako_reply,
)
from adapters.outbound.discord.gateway import DiscordInteractionResponder
from adapters.outbound.discord.transport import Discord
from adapters.shared.discord.component_type import ComponentType
from tests.support.zako import PNG, create_images


class ZakoResultTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = create_images(self.temp.name)

    def test_container_wraps_text_and_thumbnail_section_without_explicit_color(self):
        payload = build_zako_result_payload("ざぁこ❤️", "zako.png")
        self.assertEqual(
            payload,
            {
                "flags": 32768,
                "allowed_mentions": {"parse": []},
                "components": [
                    {
                        "type": ComponentType.CONTAINER,
                        "components": [
                            {
                                "type": ComponentType.SECTION,
                                "components": [
                                    {
                                        "type": ComponentType.TEXT_DISPLAY,
                                        "content": "ざぁこ❤️",
                                    }
                                ],
                                "accessory": {
                                    "type": ComponentType.THUMBNAIL,
                                    "media": {"url": "attachment://zako.png"},
                                },
                            }
                        ],
                    }
                ],
            },
        )

    def test_type_a_images_are_selected_independently_and_non_images_are_ignored(self):
        choose = Mock(side_effect=lambda images: images[-1])
        (self.root / "typeA" / "directory.png").mkdir()
        payload, files = prepare_zako_reply(
            "創作して❤️", image_root=self.root, choose_image=choose
        )
        choose.assert_called_once_with(
            [self.root / "typeA" / "first.png", self.root / "typeA" / "second.png"]
        )
        self.assertEqual(files, ({"filename": "zako.png", "data": PNG},))
        self.assertEqual(
            payload["components"][0]["components"][0]["components"][0]["content"],
            "創作して❤️",
        )

    def test_type_b_always_uses_thumbnail(self):
        choose = Mock(side_effect=AssertionError("TypeB must use the fixed image"))
        (self.root / "typeB" / "other.png").write_bytes(b"not selected")
        payload, files = prepare_zako_reply(
            "えっ……？", image_root=self.root, choose_image=choose
        )
        self.assertEqual(files[0]["data"], PNG)
        choose.assert_not_called()

    def test_lambda_task_root_is_used_for_bundled_assets(self):
        with (
            patch.dict("os.environ", {"LAMBDA_TASK_ROOT": self.temp.name}),
            self.assertRaises(FileNotFoundError) as caught,
        ):
            prepare_zako_reply("えっ……？")
        self.assertEqual(
            caught.exception.filename,
            str(self.root / "image" / "zako" / "typeB" / "thumbnail.png"),
        )

    def test_missing_or_empty_images_are_rejected(self):
        image = self.root / "typeB" / "thumbnail.png"
        image.unlink()
        with self.assertRaises(FileNotFoundError):
            prepare_zako_reply("えっ……？", image_root=self.root)
        image.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "Empty"):
            prepare_zako_reply("えっ……？", image_root=self.root)

    def test_unknown_text_does_not_choose_an_arbitrary_image(self):
        with self.assertRaisesRegex(ValueError, "Unknown zako text"):
            prepare_zako_reply("処理期限を過ぎました", image_root=self.root)

    def test_real_transport_sends_one_multipart_edit_with_attached_thumbnail(self):
        target = {
            "id": "777777777777777777",
            "application_id": "111111111111111111",
            "token": "test-token",
        }
        payload, files = prepare_zako_reply(
            "ざぁこ❤️", image_root=self.root, choose_image=lambda images: images[0]
        )
        with patch(
            "adapters.outbound.discord.transport.request",
            return_value=(200, b'{"id":"123"}'),
        ) as network:
            DiscordInteractionResponder(Discord("")).reply(target, payload, files=files)
        network.assert_called_once()
        host, method, path, headers, body = network.call_args.args
        self.assertEqual(
            (host, method, path),
            (
                "discord.com",
                "PATCH",
                "/api/v10/webhooks/111111111111111111/test-token/messages/@original",
            ),
        )
        self.assertNotIn("Authorization", headers)
        self.assertTrue(
            headers["Content-Type"].startswith("multipart/form-data; boundary=")
        )
        payload = json.loads(body.split(b"\r\n\r\n", 1)[1].split(b"\r\n--", 1)[0])
        self.assertEqual(payload["attachments"], [{"id": 0, "filename": "zako.png"}])
        self.assertEqual(
            (payload["content"], payload["embeds"], payload["poll"]), (None, [], None)
        )
        self.assertEqual(
            payload["components"][0]["components"][0]["accessory"]["media"]["url"],
            "attachment://zako.png",
        )
        self.assertIn(PNG, body)
