"""Orchestrates the data → signal → guardrail → risk → execution pipeline."""

import logging
import time
from datetime import datetime, timezone
from typing import Optional

import MetaTrader5 as mt5
import pandas as pd

from .config import BotConfig
from .data import MarketData
from .execution import Executor
from .guardrails import GuardrailConfig, GuardrailManager
from .handoff import HandoffCoordinator
from .risk import RiskManager
from .signals import SignalEngine

log = logging.getLogger("GoldSMC.agent")


class GoldSmcAgent:
    """Orchestrates data → signal → guardrail → risk → execution."""

    def __init__(
        self,
        cfg: Optional[BotConfig] = None,
        guardrail_cfg: Optional[GuardrailConfig] = None,
        handoff: Optional[HandoffCoordinator] = None,
    ):
        self.cfg = cfg or BotConfig()
        self.data = MarketData(self.cfg)
        self.signals = SignalEngine(self.cfg)
        self.risk = RiskManager(self.cfg)
        self.executor = Executor(self.cfg)
        self.guardrails = GuardrailManager(guardrail_cfg or GuardrailConfig())
        self.handoff = handoff or HandoffCoordinator()

        self.last_bar_time: Optional[datetime] = None
        self.last_history_check = datetime.now(timezone.utc)
        self._last_halt_reason: Optional[str] = None

    # ------------------------------------------------------------------
    # MT5 connection management
    # ------------------------------------------------------------------
    def connect(self) -> bool:
        for attempt in range(1, self.cfg.max_reconnect_attempts + 1):
            if mt5.initialize():
                if mt5.symbol_select(self.cfg.symbol, True):
                    log.info("MT5 connected. Symbol %s active.", self.cfg.symbol)
                    return True
                log.error("Symbol %s could not be selected.", self.cfg.symbol)
                mt5.shutdown()
                return False
            log.warning(
                "MT5 init attempt %d/%d failed: %s",
                attempt, self.cfg.max_reconnect_attempts, mt5.last_error(),
            )
            time.sleep(self.cfg.reconnect_delay_s * attempt)
        return False

    # ------------------------------------------------------------------
    # Guardrail / handoff plumbing
    # ------------------------------------------------------------------
    def _sync_closed_trades(self) -> None:
        """Feed newly closed deals into the guardrail's loss-tracking state."""
        now = datetime.now(timezone.utc)
        for profit in self.executor.get_closed_trade_profits(self.last_history_check, now):
            self.guardrails.record_trade_result(profit)
        self.last_history_check = now

    def _guardrails_allow_new_trade(self, account_info: mt5.AccountInfo) -> bool:
        status = self.guardrails.evaluate(account_info.balance, account_info.equity)
        if status.allowed:
            self._last_halt_reason = None
            return True

        # Only escalate once per distinct reason, not on every loop tick.
        if status.reason != self._last_halt_reason:
            self.handoff.escalate(
                title="Trading halted by guardrail",
                details=status.reason or "unknown",
                context={
                    "symbol": self.cfg.symbol,
                    "balance": account_info.balance,
                    "equity": account_info.equity,
                },
            )
            self._last_halt_reason = status.reason
        return False

    # ------------------------------------------------------------------
    # Per-tick pipeline
    # ------------------------------------------------------------------
    def run_once(self, news_headlines: list[str]) -> None:
        # ── 0. Fetch tick & symbol info ──────────────────────────────
        tick = self.data.get_tick()
        sym = self.data.get_symbol_info()
        if not tick or not sym:
            return

        # Skip if the symbol isn't tradeable right now (market closed,
        # broker disabled trading, close-only mode, etc). Sending orders
        # in this state produces confusing rejections downstream.
        if sym.trade_mode in (mt5.SYMBOL_TRADE_MODE_DISABLED, mt5.SYMBOL_TRADE_MODE_CLOSEONLY):
            log.debug("Symbol trade_mode=%s — market not open for new trades.", sym.trade_mode)
            return

        ask, bid = tick.ask, tick.bid
        spread_usd = ask - bid

        if spread_usd > self.cfg.max_spread_usd:
            log.debug("Spread $%.4f above cap — skip.", spread_usd)
            return

        # ── 1. Break-even management always runs — it only reduces risk
        #        on positions already open, so guardrails don't gate it ──
        self.executor.manage_break_even(tick)

        # ── 2. Guardrails: gate any *new* risk-taking ─────────────────
        self._sync_closed_trades()
        account_info = mt5.account_info()
        if not account_info:
            log.warning("Could not fetch account info.")
            return
        if not self._guardrails_allow_new_trade(account_info):
            return

        # ── 3. Do not stack positions ────────────────────────────────
        if self.executor.has_open_position():
            return

        # ── 4. Fetch and enrich execution bars ───────────────────────
        raw_df = self.data.get_execution_bars()
        if raw_df is None or raw_df.empty:
            return

        df = self.signals.enrich(raw_df)

        # ── 5. Candle-close guard (trade on confirmed bars only) ─────
        current_bar_time = df["time"].iloc[-1]
        if self.last_bar_time == current_bar_time:
            return
        self.last_bar_time = current_bar_time

        candle = df.iloc[-2]      # last *completed* bar
        atr = candle["atr"]

        if pd.isna(atr) or atr <= 0:
            log.debug("ATR not available on candle — skip.")
            return

        # ── 6. Multi-modal filters ────────────────────────────────────
        macro = self.data.get_macro_zones()
        bias, confidence = self.signals.news_bias(news_headlines)

        log.info(
            "Bar confirmed | ATR=%.4f | Bias=%s (%+d) | Spread=$%.4f",
            atr, bias, confidence, spread_usd,
        )

        # ── 7a. SHORT setup ──────────────────────────────────────────
        if (
            candle["bearish_fvg"]
            and candle["bos_bearish"]
            and bias == "BEARISH"
            and bid >= macro["macro_resistance"] - self.cfg.macro_proximity_usd
        ):
            swing_highs = df[df["is_swing_high"]].dropna()
            if swing_highs.empty:
                return

            sl = float(swing_highs["high"].iloc[-1]) + atr * self.cfg.atr_sl_multiplier
            entry = bid
            risk = sl - entry
            if risk <= 0:
                return
            tp = entry - risk * self.cfg.min_rr

            if not self.risk.validate_rr(entry, sl, tp, "SELL"):
                return

            vol = self.risk.compute_lot(entry, sl, sym, account_info)
            if vol <= 0:
                return

            self.executor.send_order("SELL", entry, sl, tp, vol, sym)

        # ── 7b. LONG setup ───────────────────────────────────────────
        elif (
            candle["bullish_fvg"]
            and candle["bos_bullish"]
            and bias == "BULLISH"
            and ask <= macro["macro_support"] + self.cfg.macro_proximity_usd
        ):
            swing_lows = df[df["is_swing_low"]].dropna()
            if swing_lows.empty:
                return

            sl = float(swing_lows["low"].iloc[-1]) - atr * self.cfg.atr_sl_multiplier
            entry = ask
            risk = entry - sl
            if risk <= 0:
                return
            tp = entry + risk * self.cfg.min_rr

            if not self.risk.validate_rr(entry, sl, tp, "BUY"):
                return

            vol = self.risk.compute_lot(entry, sl, sym, account_info)
            if vol <= 0:
                return

            self.executor.send_order("BUY", entry, sl, tp, vol, sym)

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    def run(self, news_feed: list[str]) -> None:
        if not self.connect():
            self.handoff.escalate(
                title="MT5 connection failed at startup",
                details=f"Exhausted {self.cfg.max_reconnect_attempts} reconnect attempts.",
            )
            log.critical("Could not connect to MT5 — aborting.")
            return

        log.info("Bot running. Press Ctrl+C to stop.")
        try:
            while True:
                try:
                    self.run_once(news_feed)
                except Exception as exc:
                    log.exception("Unexpected error in pipeline: %s", exc)
                    log.info("Attempting reconnect...")
                    mt5.shutdown()
                    if not self.connect():
                        self.handoff.escalate(
                            title="MT5 reconnect failed after pipeline error",
                            details=str(exc),
                        )
                        log.critical("Reconnect failed — stopping.")
                        break
                time.sleep(self.cfg.loop_sleep_s)
        except KeyboardInterrupt:
            log.info("Shutdown requested by user.")
        finally:
            mt5.shutdown()
            log.info("MT5 connection closed.")
