"""DiscordPingUseCaseの接続確認用の入出力を定義する。"""

from dataclasses import dataclass, field
from typing import Literal

from application.messages.discord_interaction_response import InteractionCallbackType


@dataclass(frozen=True, slots=True)
class DiscordPingUseCaseInput:
    """署名検証とInteraction種別の判定を終えた、接続確認用PING。

    処理に追加の値は不要。コマンド情報・ギルド・返信Tokenを要求しない。
    """


@dataclass(frozen=True, slots=True)
class DiscordPingUseCaseOutput:
    """HTTP応答の本文へ変換するPONG。HTTPステータスの設定は入口側の責務。"""

    type: Literal[1] = field(default=InteractionCallbackType.PONG.value, init=False)
