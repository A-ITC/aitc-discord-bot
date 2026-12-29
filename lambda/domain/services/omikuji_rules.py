"""おみくじの運勢・アイテム・個別評価を抽選する。"""

import random

from domain.value_objects.omikuji import (
    DetailCategory,
    Fortune,
    OmikujiDetail,
    OmikujiResult,
    Rating,
)


LUCKY_ITEMS = (
    "リンゴ",
    "カレー",
    "地球",
    "無",
    "テンキー",
    "ピーナッツ",
    "信号機",
    "サラダチキン",
    "炭酸水",
    "ラーメン",
    "エスカルゴ",
    "マイクスタンド",
    "???",
    "インド映画",
    "ヨガ",
    "みたらし団子",
    "馬",
    "ボードゲーム",
)

DETAIL_TEXTS = {
    DetailCategory.RELATIONSHIPS: {
        Rating.GOOD: (
            "良き縁あり",
            "今の縁を大切にすること",
            "友達100人できます",
        ),
        Rating.FAIR: (
            "現状維持",
            "穏やかなる日常が続く",
            "可もなく不可もなく",
        ),
        Rating.BAD: (
            "災いの恐れあり",
            "人間関係の過去を清算する時来たれり",
            "ありとあらゆる人に注意を払え",
        ),
    },
    DetailCategory.STUDY: {
        Rating.GOOD: (
            "これまでの学びを活かす場が来る",
            "万物を完全に理解する時来たれり",
            "人類の叡智",
        ),
        Rating.FAIR: (
            "無事に進む",
            "問題なし",
            "Good",
        ),
        Rating.BAD: (
            "頭脳労働に不調が訪れる可能性",
            "記憶喪失に陥る出来事に見舞われる恐れあり",
            "悪しきものを発明する恐れあり",
        ),
    },
    DetailCategory.CREATIVITY: {
        Rating.GOOD: (
            "自分の可能性を押し上げる一年になる",
            "筆が早く進む進む",
        ),
        Rating.FAIR: (
            "良き作品に出会える",
            "万事よし",
        ),
        Rating.BAD: (
            "スランプが続く見込み",
            "混沌が出来上がる",
        ),
    },
    DetailCategory.HEALTH: {
        Rating.GOOD: (
            "調子よい日々が続く",
            "体力フルパワー",
        ),
        Rating.FAIR: (
            "良き日々を送れる",
            "うまくいく",
        ),
        Rating.BAD: (
            "石を出産しないように注意",
            "上空に気を付けること",
        ),
    },
}


def draw() -> OmikujiResult:
    """運勢・アイテム・項目ごとの評価を独立に抽選する。"""
    fortune = random.choice(tuple(Fortune))
    item = random.choice(LUCKY_ITEMS)

    # 各項目の評価を先に引き、該当する評価の文言から選ぶ。
    details = []
    for category, texts in DETAIL_TEXTS.items():
        rating = random.choice(tuple(Rating))
        details.append(OmikujiDetail(category, rating, random.choice(texts[rating])))
    return OmikujiResult(fortune, item, tuple(details))
