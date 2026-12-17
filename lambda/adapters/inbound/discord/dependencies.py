"""Shared intake, persistence and notification contracts."""
from collections.abc import Callable
from dataclasses import dataclass
from ports.command_history import CommandHistory
from ports.interaction_responder import InteractionResponder


@dataclass(frozen=True)
class IntakeDependencies:
    """コマンド受付に必要な協力オブジェクトをまとめた不変の設定。
    入力変換・履歴取得・共通実行処理・Discord応答を明示的に受け取る。
    履歴はファクトリーで渡し、初回応答前のAWS初期化を避けられる。"""
    prepare: Callable[[dict, object], dict]
    history: Callable[[], CommandHistory]
    executor: Callable[[], object]
    responder: InteractionResponder
    remaining_millis: Callable[[], int] | None = None


@dataclass(frozen=True)
class InteractionDependencies:
    """Interactionの振り分けに必要な依存をまとめる。
    共通コマンドの受付用依存を保持する。
    ルーターが内部で通信クライアントを生成せずに動作できるようにする。"""
    intake: IntakeDependencies
    mail: Callable[[], object] | None = None
