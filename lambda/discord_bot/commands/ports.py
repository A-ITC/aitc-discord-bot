"""Shared intake, persistence and notification contracts."""
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from .identity import HistoryIdentity
from .replies import ReplyTarget
from ..gatcha.valueobjects.history_status import HistoryStatus


class CommandHistory(Protocol):
    """受付処理が利用するコマンド履歴の依存契約。
    受信記録・受付失敗・未完了履歴の結果更新を定義する。
    具体的なテーブル構造やAWS SDKを受付処理へ持ち込まない。"""
    def receive(self, identity: HistoryIdentity) -> None: ...
    def record_intake_failure(self, identity: HistoryIdentity, *, retry: bool, result: str) -> bool: ...
    def update_pending(self, identity: HistoryIdentity, *, status: HistoryStatus, after_delivery: bool = False, **values) -> bool: ...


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
    def enqueue(self, job: dict) -> None: ...


@dataclass(frozen=True)
class IntakeDependencies:
    """コマンド受付に必要な協力オブジェクトをまとめた不変の設定。
    入力変換・履歴取得・キュー投入・Discord応答を明示的に受け取る。
    履歴はファクトリーで渡し、初回応答前のAWS初期化を避けられる。"""
    prepare: Callable[[dict, object], dict]
    history: Callable[[], CommandHistory]
    queue: JobQueue
    responder: InteractionResponder


@dataclass(frozen=True)
class InteractionDependencies:
    """Interactionの振り分けに必要な依存をまとめる。
    共通コマンドの受付用依存を保持する。
    ルーターが内部で通信クライアントを生成せずに動作できるようにする。"""
    intake: IntakeDependencies
