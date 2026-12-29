"""Draw one equally weighted compliment."""

from __future__ import annotations
from typing import TYPE_CHECKING

import random

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


TEXTS = (
    "えらい！",
    "すごい！",
    "神！",
    "素晴らしい！",
    "つよい！",
    "とてもえらい！",
    "最高すぎ",
    "chu!",
    "Beautiful!",
    "Wonderful!",
    "Very fine",
    "ここ10年の最高品質を上回る出来",
    "最高をはるかに超える腕前",
)


def draw(*, choose: Callable[[Sequence[str]], str] = random.choice) -> str:
    """抽選規則に従って返答文を一つ選択する。"""
    return choose(TEXTS)
