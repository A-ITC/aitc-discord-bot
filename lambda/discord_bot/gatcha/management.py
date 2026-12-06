"""Execute management operations; result notification belongs to the job runner."""
from .errors import InvalidCommand
from .subcommands import (ChannelAddSubcommand, ChannelRemoveSubcommand, RegisterSubcommand,
                          RemoveSubcommand, TimerConfigSubcommand, TimerRemoveSubcommand)


class ManagementService:
    """管理ジョブの実行先確認と操作の振り分けを担当する。
    登録元ギルドを確認し、注入されたサブコマンドを実行する。
    結果の案内文を返し、履歴確定とDiscordへの通知は呼び出し側へ委ねる。"""
    def __init__(self, commands, source_guild):
        self.commands, self.source_guild = commands, source_guild

    def execute(self, job):
        if job["guild_id"] != self.source_guild:
            raise InvalidCommand("管理操作はAITCサーバーで実行してください。")
        command = self.commands.get(job["action"]["sub_command"])
        if command is None:
            raise InvalidCommand("未対応の操作です。")
        return command.execute(job)


def management_commands(repositories, reader, source_guild, guild_ids):
    return {
        "channel add": ChannelAddSubcommand(repositories.sources, reader, source_guild),
        "channel remove": ChannelRemoveSubcommand(repositories.sources, reader, source_guild),
        "register": RegisterSubcommand(repositories.sources, repositories.works, reader, source_guild),
        "remove": RemoveSubcommand(repositories.works, reader, source_guild),
        "timer config": TimerConfigSubcommand(repositories.timers, reader, guild_ids),
        "timer remove": TimerRemoveSubcommand(repositories.timers, guild_ids),
    }
