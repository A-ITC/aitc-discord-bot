from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CommandAction:
    """履歴へ記録するコマンド名とサブコマンド名の不変の値。

    スラッシュコマンドでは先頭の名前をcommandに、残りの階層をsub_commandに保持する。
    ガチャ自動投稿ではgatchaとautoを使う。"""

    command: str
    # サブコマンドがない操作では空文字列を保持する。
    sub_command: str
