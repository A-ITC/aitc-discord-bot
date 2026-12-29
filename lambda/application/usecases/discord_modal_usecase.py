"""MODAL_SUBMITの仮応答から問い合わせ送信と最終返信を管理する。"""

import logging
from collections.abc import Callable

from application.dto.discord_modal_usecase_dto import (
    DiscordModalUseCaseInput,
    DiscordModalUseCaseOutput,
)
from application.messages.discord_interaction_response import (
    EPHEMERAL,
    InteractionCallbackType,
)
from application.services.send_mail_service import SendMailService
from domain.errors import InvalidCommand
from ports.interaction_responder import InteractionResponder

LOGGER = logging.getLogger(__name__)


class DiscordModalUseCase:
    """検証済みの問い合わせを本人限定で受け付け、結果を通知する。"""

    def __init__(
        self,
        *,
        send_mail: Callable[[], SendMailService],
        responder: InteractionResponder,
    ) -> None:
        """送信サービスの遅延取得と応答先を受け取る。"""
        self.send_mail = send_mail
        self.responder = responder

    def execute(self, request: DiscordModalUseCaseInput) -> DiscordModalUseCaseOutput:
        """仮応答後に問い合わせを送信し、結果を元返信へ反映する。"""
        # 初回応答済みなら送信サービスを取得せずに終了する。
        if not self.responder.acknowledge(
            request.target,
            {
                "type": InteractionCallbackType.DEFERRED_CHANNEL_MESSAGE_WITH_SOURCE.value,
                "data": {
                    "flags": EPHEMERAL,
                },
            },
        ):
            return DiscordModalUseCaseOutput("already_acknowledged")
        try:
            result = self.send_mail().send(request.inquiry)
        except InvalidCommand as error:
            result = str(error)
        except ValueError:
            result = "送信先のサーバーIDとチャンネルIDを確認してください。"
        except Exception as error:
            # 本文や資格情報を含む可能性がある例外本文は記録しない。
            LOGGER.error(
                "Mail processing could not complete",
                extra={
                    "exception_type": type(error).__name__,
                },
            )
            result = "処理結果を確認できませんでした。送信済みの可能性があるため、再送前にAITCの管理者へ確認してください。"
        try:
            self.responder.reply(
                request.target,
                {
                    "content": result,
                    "allowed_mentions": {
                        "parse": [],
                    },
                },
                timeout=2,
            )
        except Exception:
            LOGGER.error("Mail result notification failed")
            return DiscordModalUseCaseOutput("notification_failed")
        return DiscordModalUseCaseOutput("completed")
