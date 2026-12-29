"""問い合わせの共通送信先を検証する。"""

from domain.errors import InvalidCommand
from domain.value_objects.mail import MailDestination
from ports.mail import MailStore


def configured_destination(
    store: MailStore, guild_ids: frozenset[str]
) -> MailDestination:
    """現在の送信先を取得し、未設定や許可外の設定を拒否する。"""
    destination = store.destination()
    if destination is None:
        raise InvalidCommand(
            "問い合わせ先が未設定です。AITCの管理者に連絡してください。"
        )
    if destination.guild_id not in guild_ids:
        raise InvalidCommand(
            "問い合わせ先の設定が無効です。AITCの管理者に連絡してください。"
        )
    return destination
