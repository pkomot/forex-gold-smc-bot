"""Risk circuit-breakers that gate *new* order placement.

Guardrails never touch existing positions — those remain governed by their
own SL/TP. A tripped guardrail only stops the agent from opening further
risk, and hands control off to a human (see ``handoff.py``) until the halt
is explicitly cleared.

This module has no dependency on MetaTrader5, pandas, or numpy so it can be
unit tested in any environment.
"""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

log = logging.getLogger("GoldSMC.guardrails")


@dataclass
class GuardrailConfig:
    max_daily_loss_percent: float = 0.03       # halt for the day after -3% equity
    max_drawdown_percent: float = 0.10         # halt after -10% from peak balance
    max_consecutive_losses: int = 4            # halt after N losers in a row
    trading_start_hour_utc: int = 0            # inclusive, 24h UTC
    trading_end_hour_utc: int = 24             # exclusive
    kill_switch_file: str = "HALT"             # touch this file to force-stop
    state_file: str = "guardrail_state.json"   # persists halts across restarts


@dataclass
class GuardrailStatus:
    allowed: bool
    reason: Optional[str] = None


class GuardrailManager:
    """Tracks account/session state and decides whether new trades may fire."""

    def __init__(self, cfg: GuardrailConfig):
        self.cfg = cfg
        self.day: Optional[str] = None
        self.day_start_balance: Optional[float] = None
        self.peak_balance: Optional[float] = None
        self.consecutive_losses: int = 0
        self.halted: bool = False
        self.halt_reason: Optional[str] = None
        self._load_state()

    # ------------------------------------------------------------------
    # Persistence — a halt must survive a process restart
    # ------------------------------------------------------------------
    def _load_state(self) -> None:
        path = Path(self.cfg.state_file)
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("Could not read guardrail state file: %s", exc)
            return
        self.day = data.get("day")
        self.day_start_balance = data.get("day_start_balance")
        self.peak_balance = data.get("peak_balance")
        self.consecutive_losses = data.get("consecutive_losses", 0)
        self.halted = data.get("halted", False)
        self.halt_reason = data.get("halt_reason")

    def _save_state(self) -> None:
        path = Path(self.cfg.state_file)
        try:
            path.write_text(json.dumps({
                "day": self.day,
                "day_start_balance": self.day_start_balance,
                "peak_balance": self.peak_balance,
                "consecutive_losses": self.consecutive_losses,
                "halted": self.halted,
                "halt_reason": self.halt_reason,
            }))
        except OSError as exc:
            log.warning("Could not persist guardrail state file: %s", exc)

    # ------------------------------------------------------------------
    # Daily bookkeeping
    # ------------------------------------------------------------------
    def _roll_day(self, balance: float) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.day == today:
            return
        self.day = today
        self.day_start_balance = balance
        # A daily-loss halt is scoped to the day it was raised; other
        # circuit breakers (drawdown, consecutive losses, kill switch)
        # require an explicit reset_halt() from a human.
        if self.halt_reason and self.halt_reason.startswith("daily_loss"):
            self.halted = False
            self.halt_reason = None
        self._save_state()

    # ------------------------------------------------------------------
    # Trade outcome tracking — call once per newly closed position
    # ------------------------------------------------------------------
    def record_trade_result(self, profit: float) -> None:
        self.consecutive_losses = self.consecutive_losses + 1 if profit < 0 else 0
        self._save_state()

    def force_halt(self, reason: str) -> None:
        self.halted = True
        self.halt_reason = reason
        self._save_state()

    def reset_halt(self) -> None:
        """Clear a halt. Intended to be called by a human after review."""
        self.halted = False
        self.halt_reason = None
        self.consecutive_losses = 0
        self._save_state()

    # ------------------------------------------------------------------
    # Main gate — call before every new order attempt
    # ------------------------------------------------------------------
    def evaluate(self, balance: float, equity: float) -> GuardrailStatus:
        self._roll_day(balance)

        if Path(self.cfg.kill_switch_file).exists():
            return self._trip(f"kill switch file '{self.cfg.kill_switch_file}' present")

        if self.halted:
            return GuardrailStatus(False, self.halt_reason)

        if self.peak_balance is None or equity > self.peak_balance:
            self.peak_balance = equity
            self._save_state()

        hour = datetime.now(timezone.utc).hour
        if not (self.cfg.trading_start_hour_utc <= hour < self.cfg.trading_end_hour_utc):
            return GuardrailStatus(False, f"outside trading window (UTC hour {hour})")

        if self.consecutive_losses >= self.cfg.max_consecutive_losses:
            return self._trip(
                f"{self.consecutive_losses} consecutive losses "
                f">= limit {self.cfg.max_consecutive_losses}"
            )

        if self.day_start_balance and self.day_start_balance > 0:
            daily_loss = (self.day_start_balance - equity) / self.day_start_balance
            if daily_loss >= self.cfg.max_daily_loss_percent:
                return self._trip(
                    f"daily_loss {daily_loss:.2%} >= limit {self.cfg.max_daily_loss_percent:.2%}"
                )

        if self.peak_balance and self.peak_balance > 0:
            drawdown = (self.peak_balance - equity) / self.peak_balance
            if drawdown >= self.cfg.max_drawdown_percent:
                return self._trip(
                    f"drawdown {drawdown:.2%} >= limit {self.cfg.max_drawdown_percent:.2%}"
                )

        return GuardrailStatus(True)

    def _trip(self, reason: str) -> GuardrailStatus:
        self.force_halt(reason)
        return GuardrailStatus(False, reason)
