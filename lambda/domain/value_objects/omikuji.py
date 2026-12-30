"""おみくじの運勢・個別評価・抽選結果を表す。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
import json

from domain.value_objects.command import CommandActor


class Fortune(StrEnum):
    """全体の運勢を表す。"""

    GREAT_BLESSING = "大吉"
    BLESSING = "吉"
    FUTURE_BLESSING = "末吉"
    SMALL_CURSE = "小凶"
    CURSE = "凶"
    GREAT_CURSE = "大凶"


class DetailCategory(StrEnum):
    """個別に評価する項目を表す。"""

    RELATIONSHIPS = "縁故"
    STUDY = "学業"
    CREATIVITY = "創作"
    HEALTH = "健康"


class Rating(StrEnum):
    """個別項目の三段階評価を表す。"""

    GOOD = "良"
    FAIR = "可"
    BAD = "悪"


@dataclass(frozen=True)
class OmikujiDetail:
    """項目ごとの評価と選ばれた文言を保持する。"""

    category: DetailCategory
    rating: Rating
    text: str


@dataclass(frozen=True)
class OmikujiResult:
    """一回分のおみくじの抽選結果を保持する。"""

    fortune: Fortune
    item: str
    details: tuple[OmikujiDetail, ...]
    actor: CommandActor | None = None
    timestamp: int | None = None

    def to_json(self) -> str:
        """通知を再開できるように抽選済みの結果を文字列にする。"""
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> OmikujiResult:
        """履歴の文字列から抽選済みの結果を復元する。"""
        saved = json.loads(text)
        actor = saved.get("actor")
        return cls(
            fortune=Fortune(saved["fortune"]),
            item=saved["item"],
            details=tuple(
                OmikujiDetail(
                    category=DetailCategory(detail["category"]),
                    rating=Rating(detail["rating"]),
                    text=detail["text"],
                )
                for detail in saved["details"]
            ),
            actor=CommandActor(**actor) if actor is not None else None,
            timestamp=saved.get("timestamp"),
        )
