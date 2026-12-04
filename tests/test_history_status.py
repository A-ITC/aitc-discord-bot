from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
from discord_bot.gatcha.valueobjects.history_status import HistoryStatus


class HistoryStatusTests(unittest.TestCase):
    def test_supported_values_round_trip_and_keep_existing_log_text(self):
        for value in ('QUEUED', 'RUNNING', 'RETRY', 'SENDING', 'DELIVERED', 'SUCCESS',
                      'FAILED', 'UNKNOWN', 'EXPIRED', 'SKIPPED'):
            with self.subTest(value=value):
                status = HistoryStatus(value)
                self.assertEqual(status.value, value)
                self.assertEqual(str(status), value)
                self.assertEqual(len({status, HistoryStatus(value)}), 1)
                self.assertNotEqual(status, value)
                with self.assertRaises(AttributeError):
                    status.value = 'INVALID'

    def test_unknown_values_raise_validation_errors(self):
        for value in ('', 'success', 'SUCCESS ', 'INVALID', None, 0, True, [], {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                HistoryStatus(value)

    def test_delivered_still_requires_completion_and_unknown_must_not_be_retried(self):
        for status in HistoryStatus:
            with self.subTest(status=status):
                self.assertEqual(status.is_terminal,
                                 status.value in ('SUCCESS', 'FAILED', 'UNKNOWN', 'EXPIRED', 'SKIPPED'))


if __name__ == '__main__':
    unittest.main()
