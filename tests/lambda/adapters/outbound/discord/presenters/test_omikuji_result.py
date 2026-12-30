"""おみくじの各運勢に対応するカードと画像を検証する。"""

import unittest
from unittest.mock import patch

from adapters.outbound.discord.presenters.omikuji_result import prepare_omikuji_reply
from adapters.shared.discord.component_type import ComponentType
from domain.value_objects.command import CommandActor
from domain.value_objects.omikuji import (
    DetailCategory,
    Fortune,
    OmikujiDetail,
    OmikujiResult,
    Rating,
)
from tests.support.paths import ROOT


class OmikujiResultTests(unittest.TestCase):
    """抽選結果からComponents V2への変換を確認する。"""

    def test_each_fortune_uses_its_assigned_color_emoji_and_image(self) -> None:
        """六種類の運勢をカードの色・絵文字・添付画像と照合する。"""
        cases = (
            (Fortune.GREAT_BLESSING, 0xE23D2E, "🟥", "om0.png"),
            (Fortune.BLESSING, 0xDB740D, "🟧", "om1.png"),
            (Fortune.FUTURE_BLESSING, 0xD5D11D, "🟨", "om2.png"),
            (Fortune.SMALL_CURSE, 0x20D017, "🟩", "om3.png"),
            (Fortune.CURSE, 0x1C74E0, "🟦", "om4.png"),
            (Fortune.GREAT_CURSE, 0x4C10C6, "🟪", "om5.png"),
        )
        details = (
            OmikujiDetail(DetailCategory.RELATIONSHIPS, Rating.GOOD, "良き縁あり"),
            OmikujiDetail(DetailCategory.STUDY, Rating.FAIR, "問題なし"),
            OmikujiDetail(DetailCategory.CREATIVITY, Rating.BAD, "混沌が出来上がる"),
            OmikujiDetail(DetailCategory.HEALTH, Rating.GOOD, "体力フルパワー"),
        )
        for fortune, color, emoji, filename in cases:
            with (
                self.subTest(fortune=fortune),
                patch.dict("os.environ", LAMBDA_TASK_ROOT=str(ROOT)),
            ):
                result = OmikujiResult(
                    fortune,
                    "リンゴ",
                    details,
                    actor=CommandActor("123456789012345678", "example_user"),
                    timestamp=1798556400,
                )
                payload, files = prepare_omikuji_reply(result.to_json())
                self.assertEqual(payload["flags"], 32768)
                (container,) = payload["components"]
                self.assertEqual(container["type"], ComponentType.CONTAINER)
                self.assertEqual(container["accent_color"], color)
                section, separator, detail, date, row = container["components"]
                self.assertEqual(section["type"], ComponentType.SECTION)
                self.assertEqual(
                    [entry["content"] for entry in section["components"]],
                    [
                        "## おみくじ",
                        "example\\_userさん (<@123456789012345678>)\n"
                        f"あなたの今日の運勢は...{emoji}{fortune}{emoji}",
                        "**ラッキーアイテム** : リンゴ",
                    ],
                )
                self.assertEqual(
                    section["accessory"]["media"]["url"], f"attachment://{filename}"
                )
                self.assertEqual(separator["type"], ComponentType.SEPARATOR)
                self.assertEqual(detail["type"], ComponentType.TEXT_DISPLAY)
                self.assertEqual(
                    detail["content"].splitlines(),
                    [
                        "**縁故（良）** 良き縁あり",
                        "**学業（可）** 問題なし",
                        "**創作（悪）** 混沌が出来上がる",
                        "**健康（良）** 体力フルパワー",
                    ],
                )
                self.assertEqual(row["type"], ComponentType.ACTION_ROW)
                self.assertEqual(date["type"], ComponentType.TEXT_DISPLAY)
                self.assertEqual(date["content"], "<t:1798556400:d>")
                (button,) = row["components"]
                self.assertEqual(button["type"], ComponentType.BUTTON)
                self.assertEqual(button["label"], "おみくじを引く")
                self.assertEqual(button["custom_id"], "omikuji:redraw")
                (file,) = files
                self.assertEqual(file["filename"], filename)
                self.assertEqual(
                    file["data"], (ROOT / "image" / "omikuji" / filename).read_bytes()
                )

    def test_saved_result_without_actor_or_date_can_still_be_replied(self) -> None:
        """実行者や日時を保存する前の抽選結果も通知できることを確認する。"""
        saved = (
            '{"fortune":"吉","item":"無","details":['
            '{"category":"学業","rating":"可","text":"問題なし"}]}'
        )
        with patch.dict("os.environ", LAMBDA_TASK_ROOT=str(ROOT)):
            payload, _ = prepare_omikuji_reply(saved)
        section, _, detail, row = payload["components"][0]["components"]
        self.assertEqual(
            section["components"][1]["content"], "あなたの今日の運勢は...🟧吉🟧"
        )
        self.assertEqual(detail["content"], "**学業（可）** 問題なし")
        self.assertEqual(row["components"][0]["custom_id"], "omikuji:redraw")
