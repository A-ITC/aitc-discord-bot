"""Small contracts at application boundaries; implementations are wired by bootstrap."""

from __future__ import annotations
from typing import TYPE_CHECKING

from typing import Protocol

from domain.value_objects.original_post import OriginalPost
from domain.value_objects.source_info import (
    ChannelInfo,
    SourceMessage,
    MemberInfo,
    PublishedMessage,
)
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

    def find_by_id(self, guild_id: str, channel_id: str) -> SourceChannel | None:
        """指定したギルドとチャンネルの登録元情報を取得する。"""
        ...

    def list_active(self, guild_id: str) -> list[SourceChannel]:
        """指定したギルドの有効な登録元チャンネルを一覧で取得する。"""
        ...

    def save(
        self, guild_id: str, channel_id: str, *, active: bool, revision: str
    ) -> bool:
        """登録元チャンネルの有効状態を世代付きで保存し、反映できたかを返す。"""
        ...


class WorkStore(Protocol):
    """抽選対象として登録された作品を管理するための依存契約。
    個別取得・チャンネル別の列挙・世代付き保存・無効化を定義する。
    元投稿本文の取得は担当せず、登録情報だけを扱う。"""

    def find_by_id(
        self, guild_id: str, channel_id: str, message_id: str
    ) -> Work | None:
        """登録元のギルド・チャンネル・メッセージIDで作品の登録情報を取得する。"""
        ...

    def list_by_channel(self, guild_id: str, channel_id: str) -> list[Work]:
        """指定したチャンネルの作品を無効なものも含めて一覧で取得する。"""
        ...

    def save(
        self,
        guild_id: str,
        channel_id: str,
        message_id: str,
        *,
        active: bool,
        revision: str,
    ) -> bool:
        """作品の登録状態を世代付きで保存し、反映できたかを返す。"""
        ...

    def disable(self, guild_id: str, channel_id: str, message_id: str) -> None:
        """管理操作の世代を維持したまま指定した作品を無効にする。"""
        ...


class TimerStore(Protocol):
    """投稿先ギルドごとの自動投稿設定を扱う依存契約。
    現在設定の取得・世代付きの置換・停止を定義する。
    設定変更と配信直前の世代確認で同じ保存インターフェースを使う。"""

    def find_by_guild(self, guild_id: str) -> Timer | None:
        """指定した投稿先ギルドの自動投稿設定を取得する。"""
        ...

    def save(
        self,
        guild_id: str,
        *,
        channel_id: str,
        source_guild_id: str,
        slots: list[dict[str, int]],
        revision: str,
    ) -> bool:
        """投稿先・登録元・投稿枠を世代付きで保存し、反映できたかを返す。"""
        ...

    def stop(self, guild_id: str, *, revision: str) -> bool:
        """指定した世代で自動投稿を停止し、反映できたかを返す。"""
        ...


class WorkReader(Protocol):
    """元作品と表示に必要なDiscord情報を取得する依存契約。
    チャンネル・メッセージ・メンバー情報の取得を定義する。
    作品準備処理が具体的なHTTPクライアントに依存することを避ける。"""

    def channel(self, channel_id: str) -> ChannelInfo:
        """チャンネルの所属ギルドとテキストチャンネルかどうかを取得する。"""
        ...

    def message(self, channel_id: str, message_id: str) -> SourceMessage:
        """指定したチャンネルのメッセージと配信可能な投稿内容を取得する。"""
        ...

    def guild_member(self, guild_id: str, user_id: str) -> MemberInfo | None:
        """ギルドのメンバー情報を取得し、参照できなければNoneを返す。"""
        ...

    def attachments(self, post: OriginalPost) -> list:
        """元投稿の添付ファイルを再添付用に取得する。"""
        ...


class MemberLookup(Protocol):
    """DiscordユーザーIDからWebメンバーIDを解決する依存契約。
    対応がない場合はNoneを返し、プロフィール表示を省略できる。
    対応表の保存先や取得方法は実装側へ委ねる。"""

    def resolve(self, discord_id: str) -> str | None:
        """DiscordユーザーIDに対応するWebメンバーIDを取得し、対応がなければNoneを返す。"""
        ...


class WorkPublisher(Protocol):
    """準備済みの作品をDiscordへ公開するための依存契約。
    手動抽選は元の返信を編集し、自動投稿は新規投稿で公開する。
    再添付するファイルを受け取り、配信処理から通信実装を切り離す。"""

    def post(
        self,
        job: Mapping[str, Any],
        payload: dict,
        files: Sequence[dict[str, Any]] = (),
    ) -> PublishedMessage:
        """作品を指定のチャンネルに新規投稿し、投稿情報を返す。"""
        ...

    def reply(
        self,
        target: Mapping[str, Any],
        payload: dict,
        files: Sequence[dict[str, Any]] = (),
    ) -> PublishedMessage:
        """元の応答メッセージを作品の内容で更新し、投稿情報を返す。"""
        ...
