"""月替わり・周年投稿の引数を検証し、お知らせを配信する。"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from domain.errors import InvalidCommand
from domain.services.announcement_text import announcement_text
from domain.services.command_validation import option_names, source_guild
from domain.services.management_authorization import require_management
from domain.value_objects.announcement_type import AnnouncementType
from domain.value_objects.command import CommandArguments, CommandContext
from domain.value_objects.schedule_slot import JST
from ports.announcement import AnnouncementPublisher
from ports.execution import CommandExecution


@dataclass
class ScheduledPostStrategy:
    """指定の文面を自動または手動の投稿先へ配信する。"""

    publisher: AnnouncementPublisher
    aitc_guild: str | Callable[[], str]
    clock: Callable[[], float]
    posting = True

    def validate(
        self, options: Mapping[str, Any], context: CommandContext
    ) -> CommandArguments:
        """投稿種別と、手動で実行するユーザーの権限を検証する。"""
        option_names(options, required=("type",))
        try:
            post_type = AnnouncementType(options["type"])
        except ValueError:
            raise InvalidCommand(
                "投稿種別はJAN〜DECまたはANNUALを指定してください。"
            ) from None
        if not context.scheduled:
            require_management(
                guild_id=context.guild_id,
                roles=context.roles,
                management_guild_id=source_guild(self.aitc_guild),
            )
        return CommandArguments(
            values={
                "type": post_type,
            }
        )

    def execute(
        self,
        arguments: CommandArguments,
        context: CommandContext,
        execution: CommandExecution,
    ) -> None:
        """投稿先を照合し、Discordの投稿結果を保存する。"""
        if (
            context.guild_id != source_guild(self.aitc_guild)
            or self.publisher.channel_guild(context.channel_id) != context.guild_id
        ):
            raise InvalidCommand("AITCサーバーに所属するチャンネルに投稿してください。")
        # Discordのチャンネル確認に時間がかかった場合も、定時投稿の期限を守る。
        if context.scheduled and int(self.clock()) > context.deadline:
            execution.expire()
            return
        year = datetime.fromtimestamp(context.timestamp // 1000, tz=JST).year
        content = announcement_text(arguments.values["type"], year)
        execution.start_announcement()
        posted_message_id = self.publisher.publish(
            job_id=context.job_id, channel_id=context.channel_id, content=content
        )
        execution.announcement_delivered(posted_message_id)
