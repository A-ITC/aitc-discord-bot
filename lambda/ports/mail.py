"""問い合わせの保存とDiscord通信の境界を定義する。"""

from typing import Protocol

from domain.value_objects.mail import Inquiry, MailDestination


class MailStore(Protocol):
    """共通設定と本文を含まない送信履歴を管理する。"""

    def destination(self) -> MailDestination | None:
        """現在の共通送信先を取得する。"""
        ...

    def configure(self, destination: MailDestination, revision: str) -> bool:
        """新しい管理操作で送信先を更新する。"""
        ...

    def claim(self, inquiry: Inquiry, destination: MailDestination) -> bool:
        """同じ問い合わせの処理権を一度だけ取得する。"""
        ...

    def finish(self, interaction_id: str, status: str, message_id: str = "") -> None:
        """処理状態と成功時の投稿IDを保存する。"""
        ...

    def status(self, interaction_id: str) -> str:
        """既存の送信状態を取得する。"""
        ...


class MailGateway(Protocol):
    """問い合わせ先の検証と一度の投稿を行う。"""

    def validate(self, destination: MailDestination) -> None:
        """送信先の種別とBotの投稿権限を検証する。"""
        ...

    def send(self, inquiry: Inquiry, destination: MailDestination) -> str:
        """問い合わせを投稿し、投稿IDを返す。"""
        ...
