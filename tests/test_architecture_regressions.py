"""Behavioral regressions for dependency boundaries, leases and notification recovery."""
import json
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambda"))
from worker_helpers import process
from application.mappers.history_identity_mapper import history_identity
from adapters.config import Config
from adapters.inbound.discord.interactions import dispatch
from adapters.inbound.sqs.messages import prepare
from adapters.outbound.discord.gateway import DiscordWorkPublisher, DiscordInteractionResponder
from application.support.time_budget import TimeBudget
from domain.errors import Retryable, UnknownDelivery
from domain.value_objects.history_identity import HistoryIdentity
from adapters.inbound.sqs.worker_input import worker_input
from adapters.inbound.sqs.scheduled_message import decode_scheduled_message
from adapters.inbound.discord.dependencies import IntakeDependencies, InteractionDependencies
from adapters.outbound.discord.transport import Discord, DiscordError, request
from domain.value_objects.history_status import HistoryStatus as Status
import test_gatcha as fixtures
from test_gatcha import add_work, command, interaction, job, SOURCE, DEST, APP, NOW


class ArchitectureRegressionTests(unittest.TestCase):
    """責務分離後の障害復旧と依存境界を検証する回帰テスト。
    リース保護・通知だけの再試行・初回応答・時間予算を確認する。
    メモリー上の保存先と通信モックを使い、外部サービスは変更しない。"""
    def setUp(self):
        fixture = fixtures.DeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.service, self.repositories = fixture.service, fixture.repositories
        self.discord = fixture.discord

    def test_intake_failure_cannot_reopen_an_active_management_lease(self):
        value = job("channel_add", guild=SOURCE)
        history = self.repositories.slash_commands_history
        identity = history_identity(value)
        history.receive(identity)
        claimed = history.claim(identity, NOW)
        self.assertFalse(history.record_intake_failure(identity, retry=True, result="intake_failure"))
        self.assertIsNone(history.claim(identity, NOW + 1))
        self.assertEqual(history.find_by_job(identity).lease_until, claimed.lease_until)

    def test_failed_operation_retries_only_its_error_notification(self):
        value = job("channel_add", guild=SOURCE)
        self.discord.channel.side_effect = DiscordError(403)
        self.discord.reply.side_effect = Retryable("429")
        with self.assertRaises(Retryable):
            process(self.service, value)
        history = self.repositories.slash_commands_history
        pending = history.find_by_job(value)
        self.assertIs(pending.status, Status.NOTIFYING)
        self.assertIs(pending.completion_status, Status.FAILED)
        self.discord.reply.side_effect = None
        process(self.service, value)
        self.discord.channel.assert_called_once()
        self.assertEqual(self.discord.reply.call_count, 2)
        self.assertIs(history.find_by_job(value).status, Status.FAILED)

    def test_successful_management_is_not_reapplied_when_reply_result_is_unknown(self):
        value = job("channel_add", guild=SOURCE)
        self.discord.reply.side_effect = UnknownDelivery("timeout")
        with patch.object(self.repositories.sources, "save", wraps=self.repositories.sources.save) as save:
            with self.assertRaises(Retryable):
                process(self.service, value)
            self.assertTrue(self.repositories.sources.find_by_id(SOURCE, value["channel_id"]).active)
            self.discord.reply.side_effect = None
            process(self.service, value)
            save.assert_called_once()
        history = self.repositories.slash_commands_history.find_by_job(value)
        self.assertIs(history.status, Status.SUCCESS)
        self.assertNotIn(value["token"], str(self.fixture.store.items))

    def test_late_intake_error_does_not_reset_pending_result_notification(self):
        value = job("channel_add", guild=SOURCE)
        self.discord.reply.side_effect = Retryable("429")
        with self.assertRaises(Retryable):
            process(self.service, value)
        history = self.repositories.slash_commands_history
        self.assertFalse(history.record_intake_failure(history_identity(value), retry=True, result="intake_failure"))
        self.assertIs(history.find_by_job(value).status, Status.NOTIFYING)

    def test_worker_replaces_public_intake_warning_with_result_in_original_reply(self):
        add_work(self.fixture.store)
        incoming = interaction(options=[{"type": 1, "name": "draw"}])
        value = prepare(incoming, Config(APP, b"0" * 32, frozenset({SOURCE, DEST})), now=NOW)
        client, queue = Discord("bot-token"), Mock()
        queue.enqueue.side_effect = Retryable("accepted_but_response_lost")
        dependencies = InteractionDependencies(
            IntakeDependencies(lambda *_: value, lambda: self.repositories.slash_commands_history, queue, client))
        requests = []
        def network(host, method, path, headers, body, **kwargs):
            data = json.loads(body) if body else {}
            requests.append((method, path, headers, data))
            return (204, b"") if path.endswith('/callback') else (200, b'{"id":"666666666666666666"}')
        self.service.delivery.publisher = DiscordWorkPublisher(client)
        self.service.notifier.responder = DiscordInteractionResponder(client)
        with patch("adapters.outbound.discord.transport.request", side_effect=network):
            with self.assertLogs(level="ERROR"):
                self.assertIsNone(dispatch(incoming, Config(APP, b"0" * 32, frozenset({SOURCE})), dependencies))
            process(self.service, value)
        self.assertEqual(requests[0][3], {"type": 5})
        public = [r for r in requests if r[0] == 'POST' and '/channels/' in r[1]]
        self.assertEqual(public, [])
        self.assertEqual(requests[-1][0], 'PATCH')
        self.assertTrue(requests[-1][1].endswith('/messages/@original'))
        self.assertEqual(requests[-1][3]['flags'], 32768)
        self.assertIn('components', requests[-1][3])
        self.assertIsNone(requests[-1][3]['content'])
        self.assertEqual(requests[-1][3]['embeds'], [])
        self.assertIsNone(requests[-1][3]['poll'])
        self.assertNotIn('Authorization', requests[-1][2])
        self.assertEqual(self.repositories.slash_commands_history.find_by_job(
            history_identity({**value, 'action': {'command': 'gatcha', 'sub_command': 'draw'}})).result, 'completed')
        self.assertIs(self.repositories.gatcha_history.find_by_job(
            {**value, 'action': {'command': 'gatcha', 'sub_command': 'draw'}, 'source_guild_id': SOURCE}).status, Status.SUCCESS)

    def test_preparation_exceeding_budget_does_not_start_a_send(self):
        add_work(self.fixture.store)
        elapsed = [0.0]
        self.service.delivery.budget_factory = lambda: TimeBudget(clock=lambda: elapsed[0])
        def slow_lookup(*args):
            elapsed[0] = 36
            return None
        self.fixture.lookup.resolve.side_effect = slow_lookup
        with self.assertRaises(Retryable):
            process(self.service, job())
        self.discord.reply.assert_not_called()
        self.assertIs(self.repositories.gatcha_history.find_by_job(job()).status, Status.RETRY)

    def test_catalogue_reads_are_part_of_preparation_budget(self):
        add_work(self.fixture.store)
        elapsed = [0.0]
        self.service.delivery.budget_factory = lambda: TimeBudget(clock=lambda: elapsed[0])
        original = self.repositories.sources.list_active
        def slow_catalogue(guild):
            result = original(guild)
            elapsed[0] = 36
            return result
        with patch.object(self.repositories.sources, "list_active", side_effect=slow_catalogue):
            with self.assertRaises(Retryable):
                process(self.service, job())
        self.discord.message.assert_not_called()
        self.discord.reply.assert_not_called()

    def test_ping_is_acknowledged_even_when_audit_storage_is_unavailable(self):
        incoming = interaction(name="ping")
        events = []
        responder = Mock()
        responder.acknowledge.side_effect = lambda *_: events.append("acknowledged")
        def unavailable_history():
            events.append("storage")
            raise RuntimeError("unavailable")
        dependencies = InteractionDependencies(
            IntakeDependencies(prepare, unavailable_history, Mock(), responder))
        with self.assertLogs(level="ERROR"):
            self.assertIsNone(dispatch(incoming, Config(APP, b"0" * 32, frozenset({SOURCE})), dependencies))
        self.assertEqual(events, ["acknowledged", "storage"])
        self.assertEqual(responder.acknowledge.call_args.args[1], {"type": 5})

    def test_history_identity_has_no_reply_credentials_and_is_immutable(self):
        identity = history_identity(job())
        self.assertNotIn("test-token", repr(identity))
        self.assertFalse(hasattr(identity, "token"))
        with self.assertRaises(AttributeError):
            identity.job_id = "other"

    def test_invalid_job_is_rejected_before_any_repository_or_discord_access(self):
        value = dict(job("timer_config", guild=SOURCE, args={"guild": DEST}))
        with self.assertRaises(ValueError):
            process(self.service, value)
        self.assertEqual(self.fixture.store.items.keys(), {(f"SOURCES|{SOURCE}", value["channel_id"])})
        self.discord.assert_not_called()

    def test_queue_validation_rejects_bools_missing_credentials_and_automatic_tokens(self):
        for changes in ({"deadline": True}, {"created_at": -1}, {"token": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                message = prepare(interaction(name="ping"), Config(APP, b"0" * 32, frozenset({SOURCE})), now=NOW)
                worker_input({**message, **changes})
        automatic = job("auto", timer_version="v1")
        with self.assertRaises(ValueError):
            decode_scheduled_message({**automatic, "token": "private"})

    def test_illegal_transition_cannot_regress_a_completed_delivery(self):
        value = job()
        identity = history_identity(value)
        history = self.repositories.gatcha_history
        history.update(identity, status=Status.SUCCESS)
        execution = self.service.execution_for(identity)
        with self.assertRaises(Retryable):
            execution.retry()
        self.assertIs(history.find_by_job(identity).status, Status.SUCCESS)

    def test_slow_stream_is_stopped_and_write_result_is_marked_unknown(self):
        for writing, error in ((False, Retryable), (True, UnknownDelivery)):
            elapsed = [0.0]
            response = Mock(status=200)
            def chunk(_):
                elapsed[0] += 0.6
                return b"part"
            response.read1.side_effect = chunk
            connection = Mock()
            connection.getresponse.return_value = response
            budget = TimeBudget(seconds=1, clock=lambda: elapsed[0])
            with self.subTest(writing=writing), patch("adapters.outbound.discord.transport.HTTPSConnection", return_value=connection):
                with self.assertRaises(error), budget.activate():
                    request("discord.com", "POST" if writing else "GET", "/test", {}, writing=writing)
            self.assertEqual(response.read1.call_count, 2)
            connection.close.assert_called_once()

    def test_lambda_remaining_time_reserves_room_for_persistence(self):
        budget = TimeBudget(remaining_millis=lambda: 12_000, clock=lambda: 10)
        self.assertEqual(budget.timeout(5), 2)



if __name__ == "__main__":
    unittest.main()
