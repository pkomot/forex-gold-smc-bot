import json
import tempfile
import unittest
from pathlib import Path

from gold_smc_bot.handoff import HandoffCoordinator, Notifier


class RecordingNotifier(Notifier):
    def __init__(self):
        self.events = []

    def notify(self, title: str, details: str) -> None:
        self.events.append((title, details))


class HandoffCoordinatorTestCase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.log_file = Path(self._tmpdir.name) / "handoff_log.jsonl"

    def test_escalate_forwards_to_notifier(self):
        notifier = RecordingNotifier()
        coordinator = HandoffCoordinator(notifier=notifier, log_file=str(self.log_file))

        coordinator.escalate("Trading halted", "daily_loss 4% >= limit 3%")

        self.assertEqual(notifier.events, [("Trading halted", "daily_loss 4% >= limit 3%")])

    def test_escalate_appends_jsonl_record(self):
        notifier = RecordingNotifier()
        coordinator = HandoffCoordinator(notifier=notifier, log_file=str(self.log_file))

        coordinator.escalate("A", "details-a", context={"symbol": "XAUUSD"})
        coordinator.escalate("B", "details-b")

        lines = self.log_file.read_text().strip().splitlines()
        self.assertEqual(len(lines), 2)

        first = json.loads(lines[0])
        self.assertEqual(first["title"], "A")
        self.assertEqual(first["details"], "details-a")
        self.assertEqual(first["context"], {"symbol": "XAUUSD"})
        self.assertIn("timestamp", first)

        second = json.loads(lines[1])
        self.assertEqual(second["context"], {})

    def test_default_notifier_logs_critical(self):
        coordinator = HandoffCoordinator(log_file=str(self.log_file))
        with self.assertLogs("GoldSMC.handoff", level="CRITICAL") as cm:
            coordinator.escalate("Trading halted", "kill switch present")
        self.assertTrue(any("Trading halted" in line for line in cm.output))


if __name__ == "__main__":
    unittest.main()
