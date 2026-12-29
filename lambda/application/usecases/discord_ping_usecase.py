"""Discordの接続確認用PINGへ、同期的にPONGを返す。"""

from application.dto.discord_ping_usecase_dto import (
    DiscordPingUseCaseInput,
    DiscordPingUseCaseOutput,
)


class DiscordPingUseCase:
    """履歴・SQS・Discord APIへの通信を必要としない接続確認処理。"""

    def execute(self, request: DiscordPingUseCaseInput) -> DiscordPingUseCaseOutput:
        """検証済みの接続確認PINGに対応するPONGを返す。"""
        # 接続確認用のPONGを、外部通信なしで返す。
        return DiscordPingUseCaseOutput()
