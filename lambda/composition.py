"""Composition root: lazy infrastructure and concrete use-case dependencies."""

from __future__ import annotations
from typing import TYPE_CHECKING

import time
from functools import cache
from adapters import aws_runtime as runtime
from domain.value_objects.discord_id import DiscordId

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from typing import Any
    from adapters.outbound.dynamodb import GatchaRepositories
    from adapters.outbound.discord.transport import Discord
    from boto3.session import Session
    from domain.entities.work import Work
    from domain.value_objects.history_identity import HistoryIdentity
    from ports.gatcha import MemberLookup
    from ports.work_delivery import WorkDelivery


def interaction_dependencies(*, remaining_millis: Callable[[], int] | None = None):
    """Interaction処理の依存関係を遅延解決で組み立てる。"""
    from adapters.inbound.discord.dependencies import (
        IntakeDependencies,
        InteractionDependencies,
    )
    from adapters.inbound.discord.command_input import prepare
    from adapters.outbound.discord.transport import Discord
    from adapters.outbound.discord.gateway import DiscordInteractionResponder

    @cache
    def infrastructure():
        return runtime.aws()

    def executor():
        import os

        repositories, _, session = infrastructure()
        return execution_service(
            repositories,
            session,
            set(os.environ["ALLOWED_GUILD_IDS"].split(",")),
            remaining_millis=remaining_millis,
        )

    @cache
    def mail_gateway():
        """問い合わせ用のBot通信を必要になった時点で組み立てる。"""
        from adapters.outbound.discord.mail_gateway import DiscordMailGateway
        from adapters.outbound.ssm.bot_token_provider import bot_token

        _, _, session = infrastructure()
        discord = LazyDependency(lambda: Discord(bot_token(session)))
        return DiscordMailGateway(discord)

    def mail_command():
        """mailコマンドからモーダル表示と設定へ接続する。"""
        import os
        from application.services.mail_command_service import MailCommandService
        from adapters.inbound.discord.mail import modal

        return MailCommandService(
            infrastructure()[0].mail,
            LazyDependency(mail_gateway),
            lambda: DiscordId(os.environ.get("AITC_GUILD_ID")).value,
            os.environ["ALLOWED_GUILD_IDS"].split(","),
            render_modal=modal,
        )

    def send_mail():
        """モーダル入力から問い合わせ送信へ接続する。"""
        import os
        from application.services.send_mail_service import SendMailService

        return SendMailService(
            infrastructure()[0].mail,
            LazyDependency(mail_gateway),
            os.environ["ALLOWED_GUILD_IDS"].split(","),
            remaining_millis=remaining_millis,
        )

    return InteractionDependencies(
        IntakeDependencies(
            prepare=prepare,
            history=lambda: infrastructure()[0].slash_commands_history,
            executor=executor,
            responder=DiscordInteractionResponder(Discord("")),
            remaining_millis=remaining_millis,
        ),
        mail_command=mail_command,
        send_mail=send_mail,
    )


def scheduler_usecase(
    guild_ids: Collection[str],
    *,
    clock: Callable[[], float] = time.time,
):
    """定時投稿のユースケースを組み立てる。"""
    from application.usecases.command_scheduler_usecase import CommandSchedulerUseCase
    from adapters.outbound.sqs.job_queue import SqsJobQueue

    # 正時と実行窓の確認後、タイマーの取得時にAWS依存を初期化する。
    @cache
    def infrastructure():
        """タイマー取得とキュー送信で同じAWS依存を共有する。"""
        return runtime.aws()

    return CommandSchedulerUseCase(
        timers=LazyDependency(lambda: infrastructure()[0].timers),
        queue=SqsJobQueue(lambda: infrastructure()[1], delay=None),
        guild_ids=frozenset(guild_ids),
        clock=clock,
    )


def build_service(
    repositories: GatchaRepositories,
    discord: Discord,
    lookup: MemberLookup,
    source_guild: str | Callable[[], str],
    guild_ids: Collection[str],
    profile_base: str,
    *,
    clock: Callable[[], float] = time.time,
    choose_work: Callable[[Sequence[Work]], Work] | None = None,
    remaining_millis: Callable[[], int] | None = None,
):
    """コマンドの実行と通知の依存関係を組み立てる。"""
    from application.services.execution import Execution
    from application.services.result_notifier import ResultNotifier
    from application.services.command_executor import CommandExecutor as Service
    from application.services.command_planner import CommandPlanner
    from application.services.reply_delivery import ReplyDelivery
    from adapters.outbound.discord.gateway import DiscordInteractionResponder
    from adapters.outbound.discord.presenters.omikuji_result import (
        prepare_omikuji_reply,
    )
    from adapters.outbound.discord.presenters.zako_result import prepare_zako_reply

    delivery = build_delivery(
        repositories,
        discord,
        lookup,
        guild_ids,
        profile_base,
        clock=clock,
        choose_work=choose_work,
        remaining_millis=remaining_millis,
    )

    def execution_for(identity: HistoryIdentity):
        """履歴識別情報に対応する実行状態を生成する。"""
        return Execution(repositories.history_for(identity), identity)

    return Service(
        execution_for=execution_for,
        delivery=delivery,
        dispatcher=CommandPlanner(
            lambda target: command_dispatcher(
                repositories,
                discord,
                delivery if target is None else ReplyDelivery(delivery, target),
                source_guild,
                guild_ids,
                clock=clock,
            )
        ),
        notifier=ResultNotifier(
            DiscordInteractionResponder(discord),
            renderers={
                "zako": prepare_zako_reply,
                "omikuji": prepare_omikuji_reply,
            },
            clock=clock,
        ),
        command_history=repositories.slash_commands_history,
        clock=clock,
    )


def build_delivery(
    repositories: GatchaRepositories,
    discord: Discord,
    lookup: MemberLookup,
    guild_ids: Collection[str],
    profile_base: str,
    *,
    clock: Callable[[], float] = time.time,
    choose_work: Callable[[Sequence[Work]], Work] | None = None,
    remaining_millis: Callable[[], int] | None = None,
):
    """作品の準備と公開送信の依存関係を組み立てる。"""
    from application.support.time_budget import TimeBudget
    from application.services.delivery_service import DeliveryService
    from domain.services.gatcha_rules import choose
    from application.services.work_preparer import WorkPreparer
    from adapters.outbound.discord.presenters.gatcha_result import (
        build_gatcha_result_payload,
    )
    from adapters.outbound.discord.gateway import (
        DiscordWorkReader,
        DiscordWorkPublisher,
    )

    return DeliveryService(
        sources=repositories.sources,
        works=repositories.works,
        timers=repositories.timers,
        history=repositories.gatcha_history,
        locks=repositories.delivery_locks,
        preparer=WorkPreparer(
            DiscordWorkReader(discord),
            lookup,
            profile_base,
            renderer=build_gatcha_result_payload,
        ),
        publisher=DiscordWorkPublisher(discord),
        guild_ids=guild_ids,
        clock=clock,
        choose_work=choose_work or choose,
        budget_factory=lambda: TimeBudget(remaining_millis=remaining_millis),
    )


class LazyDependency:
    """Resolve an infrastructure dependency on first use, not strategy registration."""

    def __init__(self, factory: Callable[[], Any]):
        """処理に必要な依存関係と設定を保持する。"""
        self.factory = cache(factory)

    def __getattr__(self, name: str):
        """解決した依存先の属性を取得する。"""
        return getattr(self.factory(), name)


def command_dispatcher(
    repositories: GatchaRepositories,
    discord: Discord,
    delivery: WorkDelivery,
    source_guild: str | Callable[[], str],
    guild_ids: Collection[str],
    *,
    clock: Callable[[], float] = time.time,
):
    """コマンド名に対応するStrategyを組み立てる。"""
    from adapters.outbound.discord.gateway import (
        DiscordAnnouncementPublisher,
        DiscordWorkReader,
    )
    from domain.strategies.command_dispatcher import CommandDispatcher
    from domain.strategies.ping_strategy import PingStrategy
    from domain.strategies.zako_strategy import ZakoStrategy
    from domain.strategies.homeru_strategy import HomeruStrategy
    from domain.strategies.omikuji_strategy import OmikujiStrategy
    from domain.strategies.gatcha_draw_strategy import GatchaDrawStrategy
    from domain.strategies.gatcha_channel_add_strategy import GatchaChannelAddStrategy
    from domain.strategies.gatcha_channel_remove_strategy import (
        GatchaChannelRemoveStrategy,
    )
    from domain.strategies.gatcha_timer_config_strategy import GatchaTimerConfigStrategy
    from domain.strategies.gatcha_timer_remove_strategy import GatchaTimerRemoveStrategy
    from domain.strategies.gatcha_register_strategy import GatchaRegisterStrategy
    from domain.strategies.gatcha_remove_strategy import GatchaRemoveStrategy
    from domain.strategies.scheduled_post_strategy import ScheduledPostStrategy
    from domain.value_objects.announcement_type import SCHEDULED_POST

    # Resolving repositories is deferred, including during ping-only execution.
    sources = LazyDependency(lambda: repositories.sources)
    works = LazyDependency(lambda: repositories.works)
    timers = LazyDependency(lambda: repositories.timers)
    reader = DiscordWorkReader(discord)
    return CommandDispatcher(
        {
            "ping": PingStrategy(),
            "zako": ZakoStrategy(),
            "homeru": HomeruStrategy(),
            "omikuji": OmikujiStrategy(),
            SCHEDULED_POST: ScheduledPostStrategy(
                DiscordAnnouncementPublisher(discord), source_guild, clock
            ),
            "gatcha draw": GatchaDrawStrategy(delivery, source_guild),
            "gatcha channel add": GatchaChannelAddStrategy(
                sources, reader, source_guild
            ),
            "gatcha channel remove": GatchaChannelRemoveStrategy(
                sources, reader, source_guild
            ),
            "gatcha timer config": GatchaTimerConfigStrategy(
                timers, reader, source_guild, frozenset(guild_ids)
            ),
            "gatcha timer remove": GatchaTimerRemoveStrategy(
                timers, source_guild, frozenset(guild_ids)
            ),
            "gatcha register": GatchaRegisterStrategy(
                sources, works, reader, source_guild
            ),
            "gatcha remove": GatchaRemoveStrategy(works, reader, source_guild),
        }
    )


def execution_service(
    repositories: GatchaRepositories,
    session: Session,
    guild_ids: Collection[str],
    *,
    remaining_millis: Callable[[], int] | None = None,
    clock: Callable[[], float] = time.time,
):
    """Build shared execution without fetching tokens, mappings or gatcha settings for ping."""
    import os
    from application.services.execution import Execution
    from application.services.result_notifier import ResultNotifier
    from application.services.command_executor import CommandExecutor as Service
    from application.services.command_planner import CommandPlanner
    from application.services.reply_delivery import ReplyDelivery
    from adapters.outbound.discord.transport import Discord
    from adapters.outbound.discord.gateway import DiscordInteractionResponder
    from adapters.outbound.discord.presenters.omikuji_result import (
        prepare_omikuji_reply,
    )
    from adapters.outbound.discord.presenters.zako_result import prepare_zako_reply

    def bot_discord():
        from adapters.outbound.ssm.bot_token_provider import bot_token

        return Discord(bot_token(session))

    discord = LazyDependency(bot_discord)

    def source() -> str:
        """抽選元サーバーのIDを取得する。"""
        return DiscordId(os.environ.get("AITC_GUILD_ID")).value

    def delivery_service():
        _, profile = runtime.settings()
        return build_delivery(
            repositories,
            discord,
            LazyDependency(runtime.member_mappings),
            guild_ids,
            profile,
            clock=clock,
            remaining_millis=remaining_millis,
        )

    delivery = LazyDependency(delivery_service)
    return Service(
        execution_for=lambda identity: Execution(
            repositories.history_for(identity), identity
        ),
        delivery=delivery,
        dispatcher=CommandPlanner(
            lambda target: command_dispatcher(
                repositories,
                discord,
                delivery if target is None else ReplyDelivery(delivery, target),
                source,
                guild_ids,
                clock=clock,
            )
        ),
        notifier=ResultNotifier(
            DiscordInteractionResponder(Discord("")),
            renderers={
                "zako": prepare_zako_reply,
                "omikuji": prepare_omikuji_reply,
            },
            clock=clock,
        ),
        command_history=repositories.slash_commands_history,
        clock=clock,
    )
