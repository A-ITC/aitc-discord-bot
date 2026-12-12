"""Connect a selected domain strategy to execution, keeping tokens in application."""
from application.dto.command_worker_dto import ExecutionPlan
from application.mappers.history_identity_mapper import execution_job
from domain.value_objects.command import CommandContext


class CommandPlanner:
    def __init__(self, dispatcher):
        self.dispatcher = dispatcher

    def execute(self, request):
        legacy = request.legacy_job is not None
        job = request.legacy_job if legacy else execution_job(request.message)
        context = CommandContext(
            job_id=job["id"], guild_id=job["guild_id"], channel_id=job["channel_id"],
            timestamp=job["timestamp"], created_at=job["created_at"], deadline=job["deadline"],
            roles=tuple(request.message.get("roles", ())), message_menu=request.message_menu,
            trusted_legacy=legacy,
        )
        strategy = self.dispatcher.select(request.command.name)
        arguments = strategy.validate(request.command.options, context)
        # Old jobs retain their accepted source and arguments during the rollout.
        if not legacy:
            job = {**job, "args": dict(arguments.values)}
            if arguments.source_guild_id is not None:
                job["source_guild_id"] = arguments.source_guild_id
        elif strategy.posting:
            from dataclasses import replace
            arguments = replace(arguments, source_guild_id=job["source_guild_id"])
        return ExecutionPlan(job, lambda execution: strategy.execute(arguments, context, execution),
                             posting=strategy.posting)
