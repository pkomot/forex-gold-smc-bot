import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from gold_smc_bot.guardrails import GuardrailConfig, GuardrailManager


class GuardrailTestCase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        tmp = Path(self._tmpdir.name)
        self.state_file = tmp / "state.json"
        self.kill_switch_file = tmp / "HALT"

    def make_manager(self, **overrides) -> GuardrailManager:
        cfg = GuardrailConfig(
            state_file=str(self.state_file),
            kill_switch_file=str(self.kill_switch_file),
            **overrides,
        )
        return GuardrailManager(cfg)

    def test_allows_trade_by_default(self):
        gm = self.make_manager()
        status = gm.evaluate(balance=10_000, equity=10_000)
        self.assertTrue(status.allowed)
        self.assertIsNone(status.reason)

    def test_kill_switch_file_halts(self):
        gm = self.make_manager()
        self.kill_switch_file.write_text("stop")
        status = gm.evaluate(balance=10_000, equity=10_000)
        self.assertFalse(status.allowed)
        self.assertIn("kill switch", status.reason)

    def test_consecutive_losses_halts(self):
        gm = self.make_manager(max_consecutive_losses=3)
        for _ in range(3):
            gm.record_trade_result(-50.0)
        status = gm.evaluate(balance=10_000, equity=10_000)
        self.assertFalse(status.allowed)
        self.assertIn("consecutive losses", status.reason)

    def test_win_resets_consecutive_losses(self):
        gm = self.make_manager(max_consecutive_losses=3)
        gm.record_trade_result(-50.0)
        gm.record_trade_result(-50.0)
        gm.record_trade_result(75.0)
        self.assertEqual(gm.consecutive_losses, 0)
        status = gm.evaluate(balance=10_000, equity=10_000)
        self.assertTrue(status.allowed)

    def test_daily_loss_halts(self):
        gm = self.make_manager(max_daily_loss_percent=0.03)
        gm.evaluate(balance=10_000, equity=10_000)  # establishes day_start_balance
        status = gm.evaluate(balance=10_000, equity=9_600)  # -4%
        self.assertFalse(status.allowed)
        self.assertIn("daily_loss", status.reason)

    def test_drawdown_halts(self):
        gm = self.make_manager(max_drawdown_percent=0.10)
        gm.evaluate(balance=10_000, equity=10_000)   # sets peak
        gm.evaluate(balance=10_000, equity=11_000)    # new peak
        status = gm.evaluate(balance=10_000, equity=9_800)  # -10.9% off peak
        self.assertFalse(status.allowed)
        self.assertIn("drawdown", status.reason)

    def test_trading_window_blocks_outside_hours(self):
        now_hour = datetime.now(timezone.utc).hour
        start = (now_hour + 1) % 24
        end = (start + 1) % 24 or 24
        gm = self.make_manager(trading_start_hour_utc=start, trading_end_hour_utc=end)
        status = gm.evaluate(balance=10_000, equity=10_000)
        self.assertFalse(status.allowed)
        self.assertIn("trading window", status.reason)

    def test_reset_halt_clears_state(self):
        gm = self.make_manager(max_consecutive_losses=1)
        gm.record_trade_result(-50.0)
        status = gm.evaluate(balance=10_000, equity=10_000)
        self.assertFalse(status.allowed)

        gm.reset_halt()
        status = gm.evaluate(balance=10_000, equity=10_000)
        self.assertTrue(status.allowed)

    def test_halt_persists_across_manager_instances(self):
        gm1 = self.make_manager(max_consecutive_losses=1)
        gm1.record_trade_result(-50.0)
        gm1.evaluate(balance=10_000, equity=10_000)

        gm2 = self.make_manager(max_consecutive_losses=1)
        status = gm2.evaluate(balance=10_000, equity=10_000)
        self.assertFalse(status.allowed)


if __name__ == "__main__":
    unittest.main()
