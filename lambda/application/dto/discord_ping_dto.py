"""Discordの接続確認用PINGに対応する入出力。Slash Commandとは別契約。"""
from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True, slots=True)
class DiscordPingInput:
    """署名検証とInteraction種別の判定を終えた、接続確認用PING。

    処理に追加の値は不要。コマンド情報・ギルド・返信Tokenを要求しない。
    """


@dataclass(frozen=True, slots=True)
class DiscordPingOutput:
    """HTTP応答の本文へ変換するPONG。HTTPステータスの設定は入口側の責務。"""

    type: Literal[1] = field(default=1, init=False)
