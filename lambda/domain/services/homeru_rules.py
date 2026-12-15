"""Draw one equally weighted compliment."""
import random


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


def draw(*, choose=random.choice) -> str:
    return choose(TEXTS)
