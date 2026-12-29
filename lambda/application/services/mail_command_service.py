"""mailコマンドの共通窓口確認と設定を行う。"""

from collections.abc import Callable, Collection, Iterable

from application.services.mail_destination import configured_destination
from domain.errors import InvalidCommand
from domain.services.management_authorization import require_management
from domain.value_objects.mail import MailDestination
from ports.mail import MailGateway, MailStore


class MailCommandService:
    """mailコマンドのモーダル表示と管理操作を扱う。"""

    def __init__(
        self,
        store: MailStore,
        gateway: MailGateway,
        source_guild: Callable[[], str],
        guild_ids: Iterable[str],
        *,
        render_modal: Callable[[str, str, str], dict[str, object]],
    ) -> None:
        """保存先・検証用通信・表示変換と実行範囲を受け取る。"""
        self.store = store
        self.gateway = gateway
        self.source_guild = source_guild
        self.guild_ids = frozenset(guild_ids)
        self.render_modal = render_modal

    def open_modal(
        self, user_id: str, guild_id: str, channel_id: str
    ) -> dict[str, object]:
        """共通窓口を確認し、実行者と実行元に対応するモーダルを返す。"""
        configured_destination(self.store, self.guild_ids)
        return self.render_modal(user_id, guild_id, channel_id)

    def configure(
        self,
        guild_id: str,
        roles: Collection[str],
        destination: MailDestination,
        revision: str,
    ) -> str:
        """AITCの指定管理者だけが有効な送信先を更新する。"""
        require_management(
            guild_id=guild_id,
            roles=roles,
            management_guild_id=self.source_guild(),
        )
        if destination.guild_id not in self.guild_ids:
            raise InvalidCommand("送信先は許可済みサーバーから指定してください。")
        self.gateway.validate(destination)
        if not self.store.configure(destination, revision):
            raise InvalidCommand(
                "より新しい設定が反映済みのため、この操作は適用しませんでした。"
            )
        return "問い合わせ先を設定しました。"
