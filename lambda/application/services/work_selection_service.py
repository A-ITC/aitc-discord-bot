"""配信ごとに作品の抽選候補を取得・選択・除外する。"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from domain.entities.work import Work
from domain.errors import InvalidCommand, TooLarge, WorkUnavailable
from domain.services.gatcha_rules import candidates
from ports.delivery import DeliveryHistory
from ports.gatcha import SourceStore, WorkStore


@dataclass(slots=True)
class WorkSelection:
    """1回の配信で使う登録元・作品一覧・配信履歴・除外IDを保持する。"""

    source_guild_id: str
    channels: set[str]
    works: list[Work]
    recent: list[str]
    skipped: set[str] = field(default_factory=set)


def load_selection(
    *,
    sources: SourceStore,
    works: WorkStore,
    history: DeliveryHistory,
    guild_id: str,
    source_guild_id: str,
    mode: str,
) -> WorkSelection:
    """有効な登録元の作品と直近の配信成功履歴を取得する。"""
    channels = {channel.channel_id for channel in sources.list_active(source_guild_id)}
    registered = [
        work
        for channel_id in sorted(channels)
        for work in works.list_by_channel(source_guild_id, channel_id)
    ]
    recent = [
        item.message_id
        for item in history.list_recent_successes(guild_id, source_guild_id, mode)
        if item.message_id is not None
    ]
    return WorkSelection(source_guild_id, channels, registered, recent)


def select_work(
    selection: WorkSelection, choose_work: Callable[[Sequence[Work]], Work]
) -> Work:
    """現在の候補から次に配信を試す作品を選ぶ。"""
    choices = candidates(
        selection.works, selection.channels, selection.recent, selection.skipped
    )
    if not choices:
        raise InvalidCommand("現在配信できる登録作品がありません。")
    return choose_work(choices)


def exclude_work(
    selection: WorkSelection,
    work: Work,
    *,
    store: WorkStore,
    error: WorkUnavailable | TooLarge | None = None,
) -> None:
    """今回の抽選から作品を除外し、削除が確認できた場合は登録も無効化する。"""
    # 削除済みの作品は有効件数からも外し、次の抽選で履歴の除外条件を再評価する。
    if isinstance(error, WorkUnavailable) and error.deleted:
        store.disable(selection.source_guild_id, work.channel_id, work.message_id)
        selection.works.remove(work)
    selection.skipped.add(work.message_id)
