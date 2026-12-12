"""Validate timer options and replace the destination's weekly slot."""
from dataclasses import dataclass
from domain.services.command_validation import destination_guild, management, option_names, require_applied, selected_source, source_guild, text_channel
from domain.services.gatcha_rules import schedule, snowflake
from domain.value_objects.command import CommandArguments
from ports.gatcha import TimerStore, WorkReader

@dataclass
class GatchaTimerConfigStrategy:
    timers: TimerStore
    reader: WorkReader
    source: object
    guild_ids: frozenset[str]
    posting = False

    def validate(self, options, context):
        option_names(options, {"guild", "channel", "day", "hour"}, {"server"})
        source = source_guild(self.source)
        management(context, source)
        selected_source(options)
        return CommandArguments({
            "guild": destination_guild(options["guild"], self.guild_ids),
            "channel": snowflake(options["channel"]),
            "slots": schedule(options["day"], options["hour"]),
        }, source)

    def execute(self, arguments, context, execution):
        args = arguments.values
        text_channel(self.reader, args["channel"], args["guild"])
        require_applied(self.timers.save(args["guild"], channel_id=args["channel"],
            source_guild_id=arguments.source_guild_id, slots=args["slots"], revision=context.job_id))
        return "投稿先チャンネルと曜日・時刻を置き換えました（JST、週1枠）。"
