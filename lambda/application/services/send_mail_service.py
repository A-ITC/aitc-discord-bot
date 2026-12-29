"""問い合わせを重複せずに送信して送信状態を保存する。"""

import logging
from collections.abc import Callable, Iterable

from application.support.time_budget import TimeBudget
from application.services.mail_destination import configured_destination
from domain.errors import UnknownDelivery
from domain.value_objects.mail import Inquiry
from ports.mail import MailGateway, MailStore

LOGGER = logging.getLogger(__name__)
RESULTS = {
    "SUCCESS": "AITCへ問い合わせを送信しました。",
    "FAILED": "問い合わせを送信できませんでした。時間をおいて再実行してください。",
    "UNKNOWN": "送信結果を確認できませんでした。届いている可能性があるため、自動再送は行いません。",
}


class SendMailService:
    """問い合わせの送信と送信状態の保存を管理する。"""

    def __init__(
        self,
        store: MailStore,
        gateway: MailGateway,
        guild_ids: Iterable[str],
        *,
        remaining_millis: Callable[[], int] | None = None,
    ) -> None:
        """保存先・通信先・許可する実行範囲を受け取る。"""
        self.store = store
        self.gateway = gateway
        self.guild_ids = frozenset(guild_ids)
        self.remaining_millis = remaining_millis

    def send(self, inquiry: Inquiry) -> str:
        """本文を保存せずに処理権を取得し、結果不明時は再送を止める。"""
        destination = configured_destination(self.store, self.guild_ids)
        if not self.store.claim(inquiry, destination):
            return RESULTS.get(
                self.store.status(inquiry.interaction_id), RESULTS["UNKNOWN"]
            )
        # 読み取り失敗と、投稿開始後に結果を判断できない障害を分ける。
        status, message_id, writing = "FAILED", "", False
        try:
            with TimeBudget(
                seconds=15, remaining_millis=self.remaining_millis
            ).activate():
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
            if writing and not isinstance(
                error, (ExternalOperationRejected, Retryable, TooLarge)
            ):
                status = "UNKNOWN"
            LOGGER.warning(
                "Mail delivery failed",
                extra={
                    "interaction_id": inquiry.interaction_id,
                    "exception_type": type(error).__name__,
                    "mail_status": status,
                },
            )
        # 成功後の保存失敗でも同じイベントを再投稿しない。
        self.store.finish(inquiry.interaction_id, status, message_id)
        return RESULTS[status]
