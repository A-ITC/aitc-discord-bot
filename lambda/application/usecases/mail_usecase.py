"""問い合わせの設定と重複を防いだ送信を行う。"""
import logging

from application.support.time_budget import TimeBudget
from domain.errors import InvalidCommand, UnknownDelivery
from domain.services.gatcha_rules import ADMIN_ROLE_ID
from domain.value_objects.mail import Inquiry, MailDestination
from ports.mail import MailGateway, MailStore

LOGGER = logging.getLogger(__name__)
RESULTS = {
    "SUCCESS": "AITCへ問い合わせを送信しました。",
    "FAILED": "問い合わせを送信できませんでした。時間をおいて再実行してください。",
    "UNKNOWN": "送信結果を確認できませんでした。届いている可能性があるため、自動再送は行いません。",
}


class MailUseCase:
    """共通窓口の設定と問い合わせの送信状態を管理する。"""

    def __init__(self, store: MailStore, gateway: MailGateway, source_guild, guild_ids,
                 *, remaining_millis=None):
        """保存先・通信先・許可する実行範囲を受け取る。"""
        self.store = store
        self.gateway = gateway
        self.source_guild = source_guild
        self.guild_ids = frozenset(guild_ids)
        self.remaining_millis = remaining_millis

    def destination(self) -> MailDestination:
        """未設定や許可外の送信先を拒否する。"""
        destination = self.store.destination()
        if destination is None:
            raise InvalidCommand("問い合わせ先が未設定です。AITCの管理者に連絡してください。")
        if destination.guild_id not in self.guild_ids:
            raise InvalidCommand("問い合わせ先の設定が無効です。AITCの管理者に連絡してください。")
        return destination

    def configure(self, guild_id, roles, destination: MailDestination, revision: str) -> str:
        """AITCの指定管理者だけが有効な送信先を更新する。"""
        if guild_id != self.source_guild() or ADMIN_ROLE_ID not in roles:
            raise InvalidCommand("AITCサーバーの指定管理者ロールが必要です。")
        if destination.guild_id not in self.guild_ids:
            raise InvalidCommand("送信先は許可済みサーバーから指定してください。")
        self.gateway.validate(destination)
        if not self.store.configure(destination, revision):
            raise InvalidCommand("より新しい設定が反映済みのため、この操作は適用しませんでした。")
        return "問い合わせ先を設定しました。"

    def send(self, inquiry: Inquiry) -> str:
        """本文を保存せずに処理権を取得し、結果不明時は再送を止める。"""
        destination = self.destination()
        if not self.store.claim(inquiry, destination):
            return RESULTS.get(self.store.status(inquiry.interaction_id), RESULTS["UNKNOWN"])
        # 読み取り失敗と、投稿開始後に結果を判断できない障害を分ける。
        status, message_id, writing = "FAILED", "", False
        try:
            with TimeBudget(seconds=15, remaining_millis=self.remaining_millis).activate():
                self.gateway.validate(destination)
                self.store.finish(inquiry.interaction_id, "SENDING")
                writing = True
                message_id = self.gateway.send(inquiry, destination)
                status = "SUCCESS"
        except UnknownDelivery:
            status = "UNKNOWN"
        except Exception as error:
            from domain.errors import ExternalOperationRejected, Retryable, TooLarge
            # 例外本文やトレースへ問い合わせ本文を流さない。
            if writing and not isinstance(error, (ExternalOperationRejected, Retryable, TooLarge)):
                status = "UNKNOWN"
            LOGGER.warning("Mail delivery failed", extra={
                "interaction_id": inquiry.interaction_id,
                "exception_type": type(error).__name__,
                "mail_status": status,
            })
        # 成功後の保存失敗でも同じイベントを再投稿しない。
        self.store.finish(inquiry.interaction_id, status, message_id)
        return RESULTS[status]
