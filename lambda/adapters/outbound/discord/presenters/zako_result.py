"""Display one response and thumbnail in a Section inside a Container."""

from __future__ import annotations
from typing import TYPE_CHECKING

import os
from pathlib import Path
import random

from adapters.shared.discord.component_type import ComponentType
from domain.services.zako_rules import TYPE_A_TEXTS, TYPE_B_TEXTS

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


def prepare_zako_reply(
    text: str,
    *,
    image_root: str | os.PathLike[str] | None = None,
    choose_image: Callable[[Sequence[Path]], Path] = random.choice,
) -> tuple[dict, tuple]:
    """Use the saved text's category and select an image on each send attempt."""
    task_root = Path(
        os.environ.get("LAMBDA_TASK_ROOT", Path(__file__).resolve().parents[5])
    )
    root = Path(image_root) if image_root is not None else task_root / "image" / "zako"
    if text in TYPE_A_TEXTS:
        images = sorted(
            path
            for path in (root / "typeA").iterdir()
            if path.is_file()
            and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp"}
        )
        if not images:
            raise ValueError("No zako typeA images")
        image = choose_image(images)
    elif text in TYPE_B_TEXTS:
        image = root / "typeB" / "thumbnail.png"
    else:
        raise ValueError("Unknown zako text")
    filename = "zako" + image.suffix.lower()
    data = image.read_bytes()
    if not data:
        raise ValueError("Empty zako image")
    return build_zako_result_payload(text, filename), (
        {"filename": filename, "data": data},
    )


def build_zako_result_payload(text: str, filename: str) -> dict:
    return {
        "flags": 32768,
        "allowed_mentions": {"parse": []},
        "components": [
            {
                "type": ComponentType.CONTAINER,
                "components": [
                    {
                        "type": ComponentType.SECTION,
                        "components": [
                            {"type": ComponentType.TEXT_DISPLAY, "content": text}
                        ],
                        "accessory": {
                            "type": ComponentType.THUMBNAIL,
                            "media": {"url": "attachment://" + filename},
                        },
                    }
                ],
            }
        ],
    }
