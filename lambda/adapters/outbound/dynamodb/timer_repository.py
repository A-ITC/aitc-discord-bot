from adapters.outbound.dynamodb.dynamo_repository import DynamoRepository
from adapters.outbound.dynamodb.item_converters import timer
from domain.entities.timer import Timer


class TimerRepository(DynamoRepository[Timer]):
    """投稿先ギルドごとの自動投稿設定を保存する。
    投稿先・登録元・投稿枠を世代付きで置換する。
    停止時も世代を残し、古い設定ジョブによる自動投稿の復活を防ぐ。"""

    _data = staticmethod(timer)

    def find_by_guild(self, guild_id: str) -> Timer | None:
        return self._get("TIMERS", f"GUILD#{guild_id}")

    def list_active(self) -> list[Timer]:
        return [item for item in self._query("TIMERS") if item.active]

    def save(
        self,
        guild_id: str,
        *,
        channel_id: str,
        source_guild_id: str,
        slots: list[dict[str, int]],
        revision: str,
    ) -> bool:
        """指定した管理操作を世代付きで保存する。"""
        return self._save_revision(
            "TIMERS",
            f"GUILD#{guild_id}",
            revision,
            guild_id=guild_id,
            channel_id=channel_id,
            source_guild_id=source_guild_id,
            slots=slots,
            version=revision,
            active=True,
        )

    def stop(self, guild_id: str, *, revision: str) -> bool:
        # A tombstone prevents an older queued configuration from recreating a timer.
        """自動投稿の設定を停止状態で保存する。"""
        return self._save_revision(
            "TIMERS",
            f"GUILD#{guild_id}",
            revision,
            guild_id=guild_id,
            active=False,
            version=revision,
        )
