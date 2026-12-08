"""Lambda entry point for hourly gatcha scheduling."""
import hashlib
import json
import os
import time

from discord_bot.gatcha import runtime
from discord_bot.gatcha.domain import JST, scheduled_timestamp
from discord_bot.gatcha.valueobjects.schedule_slot import ScheduleSlot


def lambda_handler(event, context):
    runtime.settings()
    repositories, queue, _ = runtime.aws()
    stamp = scheduled_timestamp(event.get("scheduled_time"))
    scheduled_at = int(stamp.timestamp())
    now = int(time.time())
    if now < scheduled_at or now > scheduled_at + 300:
        return {"queued": 0, "result": "outside_window"}
    local = stamp.astimezone(JST)
    queued = 0
    allowed = set(os.environ["ALLOWED_GUILD_IDS"].split(","))
    for timer in repositories.timers.list_active():
        if (timer.guild_id not in allowed
                or ScheduleSlot(day=local.weekday(), hour=local.hour) not in timer.slots):
            continue
        job_id = hashlib.sha256(f"{timer.guild_id}#{scheduled_at}".encode()).hexdigest()[:24]
        job = {"version": 1, "kind": "scheduled", "id": job_id, "action": {"command": "gatcha", "sub_command": "auto"},
               "guild_id": timer.guild_id, "channel_id": timer.channel_id,
               "source_guild_id": timer.source_guild_id, "timestamp": scheduled_at * 1000,
               "created_at": scheduled_at, "deadline": scheduled_at + 300, "timer_version": timer.version}
        queue.send_message(QueueUrl=os.environ["GATCHA_QUEUE_URL"], MessageBody=json.dumps(job))
        queued += 1
    return {"queued": queued}
