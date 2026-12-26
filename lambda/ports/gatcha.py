"""Small contracts at application boundaries; implementations are wired by bootstrap."""
from __future__ import annotations
from typing import TYPE_CHECKING

from typing import Protocol

from domain.value_objects.original_post import OriginalPost
from domain.value_objects.source_info import ChannelInfo, SourceMessage, MemberInfo, PublishedMessage
from domain.entities.source_channel import SourceChannel
from domain.entities.work import Work
from domain.entities.timer import Timer

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Any


class SourceStore(Protocol):
    """作品の登録元チャンネルを管理するための依存契約。
    個別取得・有効な登録元の列挙・世代付き保存を定義する。
    管理操作と配信処理を、具体的な保存方式から切り離す。"""
    def find_by_id(self, guild_id: str, channel_id: str) -> SourceChannel | None: ...
    def list_active(self, guild_id: str) -> list[SourceChannel]: ...
    def save(self, guild_id: str, channel_id: str, *, active: bool, revision: str) -> bool: ...


class WorkStore(Protocol):
    """抽選対象として登録された作品を管理するための依存契約。
    個別取得・チャンネル別の列挙・世代付き保存・無効化を定義する。
    元投稿本文の取得は担当せず、登録情報だけを扱う。"""
    def find_by_id(self, guild_id: str, channel_id: str, message_id: str) -> Work | None: ...
    def list_by_channel(self, guild_id: str, channel_id: str) -> list[Work]: ...
    def save(self, guild_id: str, channel_id: str, message_id: str, *, active: bool, revision: str) -> bool: ...
    def disable(self, guild_id: str, channel_id: str, message_id: str) -> None: ...


class TimerStore(Protocol):
    """投稿先ギルドごとの自動投稿設定を扱う依存契約。
    現在設定の取得・世代付きの置換・停止を定義する。
    設定変更と配信直前の世代確認で同じ保存インターフェースを使う。"""
    def find_by_guild(self, guild_id: str) -> Timer | None: ...
    def save(self, guild_id: str, *, channel_id: str, source_guild_id: str, slots: list[dict[str, int]], revision: str) -> bool: ...
    def stop(self, guild_id: str, *, revision: str) -> bool: ...


class WorkReader(Protocol):
    """元作品と表示に必要なDiscord情報を取得する依存契約。
    チャンネル・メッセージ・メンバー情報の取得を定義する。
    作品準備処理が具体的なHTTPクライアントに依存することを避ける。"""
    def channel(self, channel_id: str) -> ChannelInfo: ...
    def message(self, channel_id: str, message_id: str) -> SourceMessage: ...
    def guild_member(self, guild_id: str, user_id: str) -> MemberInfo | None: ...
    def attachments(self, post: OriginalPost) -> list: ...


class MemberLookup(Protocol):
    """DiscordユーザーIDからWebメンバーIDを解決する依存契約。
    対応がない場合はNoneを返し、プロフィール表示を省略できる。
    対応表の保存先や取得方法は実装側へ委ねる。"""
    def resolve(self, discord_id: str) -> str | None: ...


class WorkPublisher(Protocol):
    """準備済みの作品をDiscordへ公開するための依存契約。
    手動抽選は元の返信を編集し、自動投稿は新規投稿で公開する。
    再添付するファイルを受け取り、配信処理から通信実装を切り離す。"""
    def post(self, job: Mapping[str, Any], payload: dict, files: Sequence[dict[str, Any]] = ()) -> PublishedMessage: ...
    def reply(self, target: Mapping[str, Any], payload: dict, files: Sequence[dict[str, Any]] = ()) -> PublishedMessage: ...
