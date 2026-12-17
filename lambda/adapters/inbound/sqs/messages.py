"""Compatibility decoder for command messages remaining in SQS."""
from adapters.inbound.discord.command_input import decode_message, prepare, wire_data

def execution_job(message):
    """引数値をコピーせず、履歴用の操作名を持つ内部実行データへ変換する。"""
    from adapters.inbound.discord.command_mapper import command_action
    from application.mappers.history_identity_mapper import execution_job as normalized_job
    return normalized_job(message, command_action(message["data"]))
