"""Composition root: create infrastructure lazily, then inject application dependencies."""
import time
from functools import cache

from .gatcha import runtime
from .gatcha.ports import IntakeDependencies, InteractionDependencies


class SqsJobQueue:
    """受付済みのジョブをSQSへ投入するアダプター。
    注入されたファクトリーから必要時にクライアントを取得する。
    ジョブのJSON化と配信遅延の指定は共通の投入処理へ委ねる。"""
    def __init__(self, client):
        self.client = client

    def enqueue(self, job):
        queue = self.client()
        runtime.enqueue(job, queue)


def interaction_dependencies():
    # Constructing this graph imports no AWS SDK and performs no I/O.
    from .gatcha.transport import Discord
    @cache
    def infrastructure():
        return runtime.aws()

    def history():
        return infrastructure()[0].slash_commands_history
    return InteractionDependencies(
        intake=IntakeDependencies(prepare=runtime.prepare, history=history,
                                  queue=SqsJobQueue(lambda: infrastructure()[1]), responder=Discord("")),
        history=history)


def build_service(repositories, discord, lookup, source_guild, guild_ids, profile_base, *,
                  clock=time.time, choose_work=None, remaining_millis=None):
    from .gatcha.budget import TimeBudget
    from .gatcha.delivery import DeliveryService
    from .gatcha.domain import choose
    from .gatcha.execution import Execution
    from .gatcha.management import ManagementService, management_commands
    from .gatcha.notification import ResultNotifier
    from .gatcha.preparation import WorkPreparer
    from .gatcha.service import Service

    delivery = DeliveryService(sources=repositories.sources, works=repositories.works, timers=repositories.timers,
        history=repositories.gatcha_history, locks=repositories.delivery_locks,
        preparer=WorkPreparer(discord, lookup, profile_base), publisher=discord,
        guild_ids=guild_ids, clock=clock, choose_work=choose_work or choose,
        budget_factory=lambda: TimeBudget(remaining_millis=remaining_millis))
    def execution_for(identity):
        return Execution(repositories.history_for(identity), identity)
    return Service(execution_for=execution_for, delivery=delivery,
                   management=ManagementService(management_commands(repositories, discord, source_guild, guild_ids), source_guild),
                   notifier=ResultNotifier(discord), command_history=repositories.slash_commands_history, clock=clock)
