"""履歴へ保存可能な経路・識別情報だけを抽出する。"""
from domain.value_objects.command_action import CommandAction
from domain.value_objects.history_identity import HistoryIdentity
from domain.value_objects.schedule_slot import ScheduleSlot


def execution_job(message):
    """形式検証済み階層から履歴用の経路を作る。任意の引数値はコピーしない。"""
    data = message["data"]
    name = data["name"]
    if data["type"] == 3 and name in ("gatcha register", "gatcha remove"):
        command, sub_command = name.split(" ", 1)
    else:
        command, path = name, []
        options = data.get("options")
        for _ in range(2):
            if not isinstance(options, list) or len(options) != 1:
                break
            option = options[0]
            if option["type"] not in (1, 2):
                break
            path.append(option["name"])
            options = option.get("options")
        sub_command = " ".join(path)
    return {**message, "action": {"command": command, "sub_command": sub_command}, "args": {}}


def history_identity(job) -> HistoryIdentity:
    if isinstance(job, HistoryIdentity):
        return job
    if job.get("kind") == "command" and "action" not in job:
        job = execution_job(job)
    action, args = job["action"], job.get("args", {})
    if (not isinstance(action, dict) or set(action) != {"command", "sub_command"}
            or not isinstance(action["command"], str) or not action["command"]
            or not isinstance(action["sub_command"], str)):
        raise ValueError("Expected a command/sub_command action map")
    return HistoryIdentity(
        job_id=job["id"], timestamp_ms=job["timestamp"], guild_id=job["guild_id"],
        channel_id=job["channel_id"], action=CommandAction(**action),
        source_guild_id=job.get("source_guild_id"), target_guild_id=args.get("guild"),
        target_channel_id=args.get("channel"), target_message_id=args.get("message_id"),
        target_slots=tuple(ScheduleSlot(**slot) for slot in args.get("slots", [])))
