"""Thin Lambda boundary for hourly Scheduler events."""
import os
import time
from adapters import aws_runtime as runtime
from adapters.inbound.scheduler.event_mapper import scheduled_timestamp
from application.dto.gatcha_scheduler_dto import GatchaSchedulerInput
from composition import scheduler_usecase


def lambda_handler(event, context):
    runtime.settings()
    repositories, queue, _ = runtime.aws()
    request = GatchaSchedulerInput(scheduled_timestamp(event.get("scheduled_time")))
    result = scheduler_usecase(repositories, queue, os.environ["ALLOWED_GUILD_IDS"].split(","),
                               clock=time.time).execute(request)
    response = {"queued": result.queued}
    if result.result != "queued":
        response["result"] = result.result
    return response
