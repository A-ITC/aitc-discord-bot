"""Small contracts at application boundaries; implementations are wired by bootstrap."""
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .jobs import HistoryIdentity, Job, ReplyTarget
from .valueobjects.history_status import HistoryStatus
from .valueobjects.source_channel import SourceChannel
from .valueobjects.work import Work
from .valueobjects.timer import Timer


class CommandHistory(Protocol):
    """受付処理が利用するコマンド履歴の依存契約。
    受信記録・受付失敗・未完了履歴の結果更新を定義する。
    具体的なテーブル構造やAWS SDKを受付処理へ持ち込まない。"""
    def receive(self, identity: HistoryIdentity) -> None: ...
    def record_intake_failure(self, identity: HistoryIdentity, *, retry: bool, result: str) -> bool: ...
    def update_pending(self, identity: HistoryIdentity, *, status: HistoryStatus, **values) -> bool: ...


class InteractionResponder(Protocol):
    """Discordへの初回応答と元メッセージ編集の依存契約。
    返信先情報と応答ペイロードを受け取り、通信実装を隠蔽する。
    受付処理や通知処理で、テスト用の実装へ差し替えられる。"""
    def acknowledge(self, target: ReplyTarget, payload: dict) -> bool: ...
    def reply(self, target: ReplyTarget, payload: dict, files=(), *, timeout: float = 5) -> dict: ...


class JobQueue(Protocol):
    """受付済みジョブを非同期処理へ渡すための依存契約。
    ジョブの投入操作だけを定義し、具体的なキュー製品を隠蔽する。
    JSON化や配信遅延などの通信上の処理は実装側が担当する。"""
    def enqueue(self, job: Job) -> None: ...


@dataclass(frozen=True)
class IntakeDependencies:
    """コマンド受付に必要な協力オブジェクトをまとめた不変の設定。
    入力変換・履歴取得・キュー投入・Discord応答を明示的に受け取る。
    履歴はファクトリーで渡し、初回応答前のAWS初期化を避けられる。"""
    prepare: Callable[[dict, object], Job]
    history: Callable[[], CommandHistory]
    queue: JobQueue
    responder: InteractionResponder


@dataclass(frozen=True)
class InteractionDependencies:
    """Interactionの振り分けに必要な依存をまとめる。
    gatchaの受付用依存と、共通コマンドの履歴取得を保持する。
    ルーターが内部で通信クライアントを生成せずに動作できるようにする。"""
    intake: IntakeDependencies
    history: Callable[[], CommandHistory]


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
    def save(self, guild_id: str, *, channel_id: str, source_guild_id: str, slots, revision: str) -> bool: ...
    def stop(self, guild_id: str, *, revision: str) -> bool: ...


class WorkReader(Protocol):
    """元作品と表示に必要なDiscord情報を取得する依存契約。
    チャンネル・メッセージ・メンバー情報の取得と添付の取得を定義する。
    作品準備処理が具体的なHTTPクライアントに依存することを避ける。"""
    def channel(self, channel_id: str) -> dict: ...
    def message(self, channel_id: str, message_id: str) -> dict: ...
    def guild_member(self, guild_id: str, user_id: str) -> dict | None: ...
    def attachments(self, message: dict, per_file_limit: int) -> list: ...


class MemberLookup(Protocol):
    """DiscordユーザーIDからWebメンバーIDを解決する依存契約。
    対応がない場合はNoneを返し、プロフィール表示を省略できる。
    対応表の保存先や取得方法は実装側へ委ねる。"""
    def resolve(self, discord_id: str) -> str | None: ...


class WorkPublisher(Protocol):
    """準備済みの作品をDiscordへ公開するための依存契約。
    手動抽選の元メッセージ編集と、自動投稿の新規送信を定義する。
    添付とペイロードを受け取り、配信処理から通信実装を切り離す。"""
    def reply(self, target: ReplyTarget, payload: dict, files=(), *, timeout: float = 5) -> dict: ...
    def post(self, job, payload: dict, files=()) -> dict: ...
