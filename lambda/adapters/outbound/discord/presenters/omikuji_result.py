"""保存済みのおみくじをDiscordの結果カードに変換する。"""

import os
from pathlib import Path
from typing import Any

from adapters.outbound.discord.presenters.user_display import format_display_name
from adapters.shared.discord.component_type import ComponentType
from adapters.shared.discord.omikuji import OMIKUJI_REDRAW_ID
from domain.value_objects.omikuji import Fortune, OmikujiResult


FORTUNE_APPEARANCE = {
    Fortune.GREAT_BLESSING: (0xE23D2E, "🟥", "om0.png"),
    Fortune.BLESSING: (0xDB740D, "🟧", "om1.png"),
    Fortune.FUTURE_BLESSING: (0xD5D11D, "🟨", "om2.png"),
    Fortune.SMALL_CURSE: (0x20D017, "🟩", "om3.png"),
    Fortune.CURSE: (0x1C74E0, "🟦", "om4.png"),
    Fortune.GREAT_CURSE: (0x4C10C6, "🟪", "om5.png"),
}


def prepare_omikuji_reply(
    text: str,
) -> tuple[dict[str, Any], tuple[dict[str, str | bytes], ...]]:
    """保存した抽選結果を描画し、該当する運勢の画像を添付する。"""
    result = OmikujiResult.from_json(text)
    color, emoji, filename = FORTUNE_APPEARANCE[result.fortune]
    task_root = Path(
        os.environ.get("LAMBDA_TASK_ROOT", Path(__file__).resolve().parents[5])
    )
    image = (task_root / "image" / "omikuji" / filename).read_bytes()
    if not image:
        raise ValueError(f"Empty omikuji image: {filename}")

    # Sectionの三つのテキスト枠に収めるため、実行者と運勢を同じ枠の別の行に置く。
    fortune = f"あなたの今日の運勢は...{emoji}{result.fortune}{emoji}"
    if result.actor is not None:
        name = format_display_name(result.actor.username)
        fortune = f"{name}さん (<@{result.actor.user_id}>)\n{fortune}"
    summary = (
        "## おみくじ",
        fortune,
        f"**ラッキーアイテム** : {result.item}",
    )
    details = "\n".join(
        f"**{detail.category}（{detail.rating}）** {detail.text}"
        for detail in result.details
    )
    date = []
    if result.timestamp is not None:
        date.append(
            {
                "type": ComponentType.TEXT_DISPLAY,
                "content": f"<t:{result.timestamp}:d>",
            }
        )
    payload = {
        "flags": 32768,
        "allowed_mentions": {
            "parse": [],
        },
        "components": [
            {
                "type": ComponentType.CONTAINER,
                "accent_color": color,
                "components": [
                    {
                        "type": ComponentType.SECTION,
                        "components": [
                            {
                                "type": ComponentType.TEXT_DISPLAY,
                                "content": content,
                            }
                            for content in summary
                        ],
                        "accessory": {
                            "type": ComponentType.THUMBNAIL,
                            "media": {
                                "url": f"attachment://{filename}",
                            },
                        },
                    },
                    {
                        "type": ComponentType.SEPARATOR,
                    },
                    {
                        "type": ComponentType.TEXT_DISPLAY,
                        "content": details,
                    },
                    *date,
                    {
                        "type": ComponentType.ACTION_ROW,
                        "components": [
                            {
                                "type": ComponentType.BUTTON,
                                "style": 1,
                                "custom_id": OMIKUJI_REDRAW_ID,
                                "label": "おみくじを引く",
                            },
                        ],
                    },
                ],
            },
        ],
    }
    files = (
        {
            "filename": filename,
            "data": image,
        },
    )
    return payload, files
