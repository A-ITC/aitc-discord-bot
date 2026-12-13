"""Safe, stable metadata for every accepted application command."""
from adapters.inbound.discord.snowflake import is_snowflake, timestamp_ms
from adapters.inbound.discord.interaction_types import command_data
from adapters.inbound.http.responses import RequestError
from adapters.inbound.discord.command_mapper import command_action as mapped_action


def command_action(data):
    action = mapped_action(command_data(data))
    return {"command": action.command, "sub_command": action.sub_command}


def message_identity(message):
    """受信境界で、検証済みメッセージから資格情報を持たない識別情報を作る。"""
    from application.mappers.history_identity_mapper import execution_job, history_identity
    return history_identity(execution_job(message, mapped_action(message["data"])))


def history_job(interaction):
    values = {name: interaction.get(name) for name in ("id", "guild_id", "channel_id")}
    if any(not is_snowflake(value) for value in values.values()):
        raise RequestError(400, "invalid_command_context")
    return {**values, "action": command_action(interaction["data"]),
            "timestamp": timestamp_ms(values["id"]), "args": {}}
