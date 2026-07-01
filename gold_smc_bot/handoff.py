"""Human handoff / escalation for events the agent should not resolve alone.

When a guardrail trips, or MT5 connectivity cannot be restored, the agent
stops taking new actions and hands the decision to a human via a
``Notifier``. Trading only resumes once a person reviews the situation and
calls ``GuardrailManager.reset_halt()``.

No dependency on MetaTrader5, pandas, or numpy — unit testable anywhere.
"""

import json
import logging
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

log = logging.getLogger("GoldSMC.handoff")


class Notifier(ABC):
    """Delivers a handoff event to a human. Swap in Slack/email/webhook impls."""

    @abstractmethod
    def notify(self, title: str, details: str) -> None:
        raise NotImplementedError


class LogNotifier(Notifier):
    """Default notifier — logs at CRITICAL so it stands out in the log stream."""

    def notify(self, title: str, details: str) -> None:
        log.critical("HANDOFF REQUIRED | %s | %s", title, details)


class HandoffCoordinator:
    """Records handoff events to an append-only log and forwards them to a notifier."""

    def __init__(self, notifier: Optional[Notifier] = None, log_file: str = "handoff_log.jsonl"):
        self.notifier = notifier or LogNotifier()
        self.log_file = Path(log_file)

    def escalate(self, title: str, details: str, context: Optional[dict] = None) -> None:
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "title": title,
            "details": details,
            "context": context or {},
        }
        try:
            with self.log_file.open("a") as fh:
                fh.write(json.dumps(event) + "\n")
        except OSError as exc:
            log.warning("Could not write handoff log: %s", exc)
        self.notifier.notify(title, details)
