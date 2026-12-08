"""Composition root: create infrastructure lazily, then inject application dependencies."""
import time
from functools import cache

from .gatcha import runtime
from .commands.ports import IntakeDependencies, InteractionDependencies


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
    from .commands.messages import prepare
    return InteractionDependencies(
        intake=IntakeDependencies(prepare=prepare, history=history,
                                  queue=SqsJobQueue(lambda: infrastructure()[1]), responder=Discord("")))


def build_service(repositories, discord, lookup, source_guild, guild_ids, profile_base, *,
                  clock=time.time, choose_work=None, remaining_millis=None):
    from .commands.execution import Execution
    from .commands.notification import ResultNotifier
    from .commands.service import Service

    delivery = build_delivery(repositories, discord, lookup, guild_ids, profile_base,
        clock=clock, choose_work=choose_work, remaining_millis=remaining_millis)
    def execution_for(identity):
        return Execution(repositories.history_for(identity), identity)
    return Service(execution_for=execution_for, delivery=delivery,
                   dispatcher=command_dispatcher(repositories, discord, delivery, source_guild, guild_ids),
                   notifier=ResultNotifier(discord, clock=clock), command_history=repositories.slash_commands_history, clock=clock)


def build_delivery(repositories, discord, lookup, guild_ids, profile_base, *,
                   clock=time.time, choose_work=None, remaining_millis=None):
    from .gatcha.budget import TimeBudget
    from .gatcha.delivery import DeliveryService
    from .gatcha.domain import choose
    from .gatcha.preparation import WorkPreparer
    return DeliveryService(sources=repositories.sources, works=repositories.works, timers=repositories.timers,
        history=repositories.gatcha_history, locks=repositories.delivery_locks,
        preparer=WorkPreparer(discord, lookup, profile_base), publisher=discord,
        guild_ids=guild_ids, clock=clock, choose_work=choose_work or choose,
        budget_factory=lambda: TimeBudget(remaining_millis=remaining_millis))


class LazyDependency:
    """Resolve an infrastructure dependency on first use, not strategy registration."""
    def __init__(self, factory):
        self.factory = cache(factory)

    def __getattr__(self, name):
        return getattr(self.factory(), name)


def command_dispatcher(repositories, discord, delivery, source_guild, guild_ids):
    from .commands.dispatcher import CommandDispatcher
    from .commands.ping_strategy import PingStrategy
    from .gatcha.strategies.gatcha_strategy import GatchaStrategy
    from .gatcha.strategies.gatcha_channel_group_strategy import GatchaChannelGroupStrategy
    from .gatcha.strategies.gatcha_timer_group_strategy import GatchaTimerGroupStrategy
    from .gatcha.strategies.gatcha_draw_strategy import GatchaDrawStrategy
    from .gatcha.strategies.gatcha_channel_add_strategy import GatchaChannelAddStrategy
    from .gatcha.strategies.gatcha_channel_remove_strategy import GatchaChannelRemoveStrategy
    from .gatcha.strategies.gatcha_register_strategy import GatchaRegisterStrategy
    from .gatcha.strategies.gatcha_remove_strategy import GatchaRemoveStrategy
    from .gatcha.strategies.gatcha_timer_config_strategy import GatchaTimerConfigStrategy
    from .gatcha.strategies.gatcha_timer_remove_strategy import GatchaTimerRemoveStrategy
    from .gatcha.subcommands import (ChannelAddSubcommand, ChannelRemoveSubcommand, RegisterSubcommand,
        RemoveSubcommand, TimerConfigSubcommand, TimerRemoveSubcommand)

    def source():
        return source_guild() if callable(source_guild) else source_guild

    def leaf(strategy, factory):
        return strategy(source_guild, guild_ids, LazyDependency(factory))

    channel = GatchaChannelGroupStrategy({
        "add": leaf(GatchaChannelAddStrategy, lambda: ChannelAddSubcommand(repositories.sources, discord, source())),
        "remove": leaf(GatchaChannelRemoveStrategy, lambda: ChannelRemoveSubcommand(repositories.sources, discord, source())),
    }, child_type=1)
    timer = GatchaTimerGroupStrategy({
        "config": leaf(GatchaTimerConfigStrategy, lambda: TimerConfigSubcommand(repositories.timers, discord, guild_ids)),
        "remove": leaf(GatchaTimerRemoveStrategy, lambda: TimerRemoveSubcommand(repositories.timers, guild_ids)),
    }, child_type=1)
    return CommandDispatcher({"ping": PingStrategy(), "gatcha": GatchaStrategy({
        "draw": (1, GatchaDrawStrategy(source_guild, guild_ids, delivery)),
        "channel": (2, channel), "timer": (2, timer),
        "register": (1, leaf(GatchaRegisterStrategy, lambda: RegisterSubcommand(repositories.sources, repositories.works, discord, source()))),
        "remove": (1, leaf(GatchaRemoveStrategy, lambda: RemoveSubcommand(repositories.works, discord, source()))),
    })})


def worker_service(repositories, session, guild_ids, *, remaining_millis=None, clock=time.time):
    """Build a worker without fetching tokens, mappings or gatcha settings for ping."""
    import os
    from .commands.execution import Execution
    from .commands.notification import ResultNotifier
    from .commands.service import Service
    from .gatcha.transport import Discord
    from .gatcha.domain import snowflake

    def bot_discord():
        from botocore.config import Config
        token = session.client("ssm", config=Config(connect_timeout=1, read_timeout=2,
            retries={"total_max_attempts": 2})).get_parameter(
                Name=os.environ["BOT_TOKEN_PARAMETER_NAME"], WithDecryption=True)["Parameter"]
        if token.get("Type") != "SecureString" or not token.get("Value"):
            raise ValueError("Bot token must be SecureString")
        return Discord(token["Value"])

    discord = LazyDependency(bot_discord)
    source = lambda: snowflake(os.environ.get("GATCHA_SOURCE_GUILD_ID"))
    def delivery_service():
        _, profile = runtime.settings()
        return build_delivery(repositories, discord, LazyDependency(runtime.member_mappings),
            guild_ids, profile, clock=clock, remaining_millis=remaining_millis)

    delivery = LazyDependency(delivery_service)
    return Service(execution_for=lambda identity: Execution(repositories.history_for(identity), identity),
        delivery=delivery, dispatcher=command_dispatcher(repositories, discord, delivery, source, guild_ids),
        notifier=ResultNotifier(Discord(""), clock=clock), command_history=repositories.slash_commands_history, clock=clock)
