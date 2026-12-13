from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CommandAction:
    """履歴へ記録するコマンド名とサブコマンド名の不変の値。
    操作の経路だけを表し、任意の引数値や返信情報は含めない。
    サブコマンドがない操作では、空文字列を保持する。"""
    command: str
    sub_command: str
