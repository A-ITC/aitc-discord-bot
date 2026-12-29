"""Tests for lambda/adapters/outbound/dynamodb/__init__.py."""

from domain.value_objects.history_status import HistoryStatus
from tests.support.repositories import job, RepositoryFixture


class RepositoryTests(RepositoryFixture):
    def test_posting_and_management_histories_have_independent_execution_states(self):
        posting, management = (
            job(),
            job("register", args={"message_id": "message", "token": "untrusted"}),
        )
        self.assertIs(
            self.repositories.history_for(posting), self.repositories.gatcha_history
        )
        self.assertIs(
            self.repositories.history_for(management),
            self.repositories.slash_commands_history,
        )
        self.repositories.gatcha_history.claim(posting, 100)
        self.repositories.slash_commands_history.claim(management, 100)
        self.repositories.slash_commands_history.update(
            management, status=HistoryStatus.SUCCESS
        )
        self.assertEqual(
            self.repositories.gatcha_history.find_by_job(posting).status,
            HistoryStatus.RUNNING,
        )
        saved = self.repositories.slash_commands_history.find_by_job(management)
        self.assertEqual(saved.target_message_id, "message")
        self.assertEqual(saved.status, HistoryStatus.SUCCESS)
        self.assertNotIn("token", str(self.table.items))
        with self.assertRaises(ValueError):
            self.repositories.gatcha_history.claim(management, 100)
        with self.assertRaises(ValueError):
            self.repositories.slash_commands_history.claim(job("auto"), 100)
