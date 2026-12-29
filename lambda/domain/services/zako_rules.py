"""Draw a category and an independent, equally weighted response text."""

from __future__ import annotations
from typing import TYPE_CHECKING

import random

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


TYPE_A_TEXTS = (
    "ざぁこ❤️",
    "ざこ❤️❤️❤️",
    "ざこ❤️　ざこ❤️　ざーこ❤️",
    "よわよわ❤️",
    "こんなことしてて、他にやることないんですかぁ？❤️",
    "ほら、頑張って❤️",
    "ざーこ❤️",
    "進捗だせっ❤️　進捗だせっ❤️❤️",
    "……ざこ❤️",
    "えー❤️　進捗まだなの？❤️",
    "創作して❤️",
    "創作やってるの？❤️",
    "がんばれ❤️　がんばれ❤️",
    "――卍解❤️",
)
TYPE_B_TEXTS = (
    "雑魚♠️",
    "えっ……？",
    "Just DO it!!!!",
    "なん……だと……？",
    "はあ……はあ……敗北者……？",
)


def draw(
    *,
    random_value: Callable[[], float] = random.random,
    choose: Callable[[Sequence[str]], str] = random.choice,
) -> str:
    """抽選規則に従って返答文を一つ選択する。"""
    return choose(TYPE_A_TEXTS if random_value() <= 0.95 else TYPE_B_TEXTS)
