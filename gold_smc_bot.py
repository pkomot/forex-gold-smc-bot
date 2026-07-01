"""
Gold SMC Execution Agent
========================
An MT5 trading agent that combines Smart Money Concepts (SMC) structure
(Fair Value Gaps, Break of Structure, swing highs/lows), ATR-based risk
management, and a lightweight news-sentiment filter to trade XAUUSD.

Design:
  - ATR-based dynamic stops instead of fixed-dollar buffers
  - Both long and short trade legs
  - Weighted multi-signal news scorer with confidence threshold
  - Break-even trail logic once price moves 1R in favour
  - MT5 auto-reconnect wrapper with exponential back-off
  - Lot-size calculation from symbol tick_value / tick_size (broker/currency agnostic)
  - Order prices rounded to the symbol's tick size/digits, and filling mode
    picked dynamically from what the symbol/broker actually supports
  - Position-level duplicate guard keyed on magic number
  - Clean separation of concerns: data / signal / risk / execution layers

DISCLAIMER: This is a template for a live-trading agent. Trading leveraged
instruments like XAUUSD carries a high risk of loss. Test thoroughly on a
demo account before considering live use, and never risk capital you can't
afford to lose.
"""

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import MetaTrader5 as mt5
import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("GoldSMC")


# ---------------------------------------------------------------------------
# Config dataclass — single source of truth for all tuneable parameters
# ---------------------------------------------------------------------------
@dataclass
class BotConfig:
    symbol: str = "XAUUSD"
    magic: int = 8_786_973
    account_id: int = 0                  # 0 = use whatever account is logged in
    risk_percent: float = 0.01           # 1 % per trade
    execution_tf: int = mt5.TIMEFRAME_M5
    lookback_tf: int = mt5.TIMEFRAME_D1
    lookback_days: int = 60
    smc_bars: int = 150                  # enough for ATR(14) + swing detection
    atr_period: int = 14
    atr_sl_multiplier: float = 1.5       # SL = entry ± 1.5 × ATR
    min_rr: float = 3.0                  # minimum risk-reward before firing
    max_spread_usd: float = 0.50         # $0.50 hard spread cap
    macro_proximity_usd: float = 20.0    # distance from macro level to qualify
    be_trigger_r: float = 1.0            # move SL to break-even after 1R profit
    max_reconnect_attempts: int = 5
    reconnect_delay_s: float = 5.0
    loop_sleep_s: float = 2.0
    news_confidence_threshold: int = 1   # net score needed to act on bias
    # Sentiment keyword lists
    bullish_gold_tokens: tuple = field(default_factory=lambda: (
        "fed cut", "rate cut", "dovish", "inflation rising",
        "yields drop", "yields fall", "geopolitical risk",
        "safe haven demand", "dollar weakness", "usd slides",
    ))
    bearish_gold_tokens: tuple = field(default_factory=lambda: (
        "fed hike", "rate hike", "hawkish", "inflation cooling",
        "yields surge", "yields rise", "strong nfp", "dollar strength",
        "risk-on", "usd rallies",
    ))


# ---------------------------------------------------------------------------
# Data layer
# ---------------------------------------------------------------------------
class MarketData:
    """Fetches and structures raw MT5 data."""

    def __init__(self, cfg: BotConfig):
        self.cfg = cfg

    def get_tick(self) -> Optional[mt5.Tick]:
        tick = mt5.symbol_info_tick(self.cfg.symbol)
        if tick is None:
            log.warning("Tick fetch failed: %s", mt5.last_error())
        return tick

    def get_symbol_info(self) -> Optional[mt5.SymbolInfo]:
        info = mt5.symbol_info(self.cfg.symbol)
        if info is None:
            log.warning("SymbolInfo fetch failed: %s", mt5.last_error())
        return info

    def get_execution_bars(self) -> Optional[pd.DataFrame]:
        bars = mt5.copy_rates_from_pos(
            self.cfg.symbol, self.cfg.execution_tf, 0, self.cfg.smc_bars
        )
        if bars is None or len(bars) < max(self.cfg.atr_period + 5, 10):
            log.warning("Execution bars fetch failed or insufficient data.")
            return None
        df = pd.DataFrame(bars)
        df["time"] = pd.to_datetime(df["time"], unit="s")
        return df

    def get_macro_zones(self) -> dict:
        bars = mt5.copy_rates_from_pos(
            self.cfg.symbol, self.cfg.lookback_tf, 0, self.cfg.lookback_days
        )
        fallback = {"macro_resistance": np.inf, "macro_support": -np.inf}
        if bars is None or len(bars) == 0:
            log.warning("Macro zone fetch returned empty.")
            return fallback
        df = pd.DataFrame(bars)
        if not {"high", "low"}.issubset(df.columns):
            return fallback
        return {
            "macro_resistance": float(df["high"].max()),
            "macro_support": float(df["low"].min()),
        }


# ---------------------------------------------------------------------------
# Signal layer
# ---------------------------------------------------------------------------
class SignalEngine:
    """Computes all technical indicators and produces trade signals."""

    def __init__(self, cfg: BotConfig):
        self.cfg = cfg

    # ------------------------------------------------------------------
    # ATR (Wilder's smoothing)
    # ------------------------------------------------------------------
    @staticmethod
    def _atr(df: pd.DataFrame, period: int) -> pd.Series:
        hi, lo, cl = df["high"], df["low"], df["close"]
        tr = pd.concat(
            [hi - lo, (hi - cl.shift(1)).abs(), (lo - cl.shift(1)).abs()], axis=1
        ).max(axis=1)
        return tr.ewm(alpha=1 / period, adjust=False).mean()

    # ------------------------------------------------------------------
    # SMC structure enrichment
    # ------------------------------------------------------------------
    def enrich(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()

        # ATR
        df["atr"] = self._atr(df, self.cfg.atr_period)

        # Swing highs / lows (simple 1-bar look-around)
        df["is_swing_high"] = (
            (df["high"] > df["high"].shift(1)) & (df["high"] > df["high"].shift(-1))
        ).fillna(False)
        df["is_swing_low"] = (
            (df["low"] < df["low"].shift(1)) & (df["low"] < df["low"].shift(-1))
        ).fillna(False)

        # --- FVG: a 3-candle pattern ---
        # Bearish FVG: candle[i-1].high < candle[i+1].low  (gap in the up-move, likely to be filled)
        df["bearish_fvg"] = (df["high"].shift(1) < df["low"].shift(-1)).fillna(False)
        # Bullish FVG: candle[i-1].low > candle[i+1].high
        df["bullish_fvg"] = (df["low"].shift(1) > df["high"].shift(-1)).fillna(False)

        # Break of Structure (BoS)
        df["bos_bearish"] = (df["close"] < df["low"].shift(1).rolling(5).min()).fillna(False)
        df["bos_bullish"] = (df["close"] > df["high"].shift(1).rolling(5).max()).fillna(False)

        return df

    # ------------------------------------------------------------------
    # News / fundamental bias
    # ------------------------------------------------------------------
    def news_bias(self, headlines: list[str]) -> tuple[str, int]:
        """
        Returns (bias_string, confidence_score).
        Uses weighted scoring — each matched token contributes ±1.
        Requires abs(score) >= news_confidence_threshold to produce a directional bias.
        """
        score = 0
        for headline in headlines:
            text = str(headline).lower()
            for token in self.cfg.bullish_gold_tokens:
                if token in text:
                    score += 1
            for token in self.cfg.bearish_gold_tokens:
                if token in text:
                    score -= 1

        threshold = self.cfg.news_confidence_threshold
        if score >= threshold:
            return "BULLISH", score
        elif score <= -threshold:
            return "BEARISH", score
        return "NEUTRAL", score


# ---------------------------------------------------------------------------
# Risk layer
# ---------------------------------------------------------------------------
class RiskManager:
    """Position sizing and trade validation."""

    def __init__(self, cfg: BotConfig):
        self.cfg = cfg

    def compute_lot(
        self,
        entry: float,
        stop_loss: float,
        symbol_info: mt5.SymbolInfo,
        account_info: mt5.AccountInfo,
    ) -> float:
        """
        Lot size = (Balance × risk%) / (SL distance in price × value_per_unit)
        where value_per_unit = tick_value / tick_size. This correctly handles
        non-USD accounts and varying pip values.
        """
        balance = account_info.balance
        risk_cash = balance * self.cfg.risk_percent
        sl_distance = abs(entry - stop_loss)

        if sl_distance < 1e-6:
            log.warning("SL distance too small — skipping lot calculation.")
            return 0.0

        tick_size = symbol_info.trade_tick_size
        tick_value = symbol_info.trade_tick_value

        if tick_size <= 0 or tick_value <= 0:
            log.warning("Invalid tick parameters from symbol_info.")
            return 0.0

        value_per_unit = tick_value / tick_size          # $/price-unit/lot
        raw_lot = risk_cash / (sl_distance * value_per_unit)

        step = symbol_info.volume_step
        if step <= 0:
            return 0.0
        sanitised = round(raw_lot / step) * step
        return float(np.clip(sanitised, symbol_info.volume_min, symbol_info.volume_max))

    def validate_rr(self, entry: float, sl: float, tp: float, direction: str) -> bool:
        risk = abs(entry - sl)
        reward = abs(entry - tp)
        if risk < 1e-6:
            return False
        rr = reward / risk
        if rr < self.cfg.min_rr:
            log.info("RR %.2f below minimum %.2f — trade skipped.", rr, self.cfg.min_rr)
            return False
        return True


# ---------------------------------------------------------------------------
# Execution layer
# ---------------------------------------------------------------------------
class Executor:
    """Sends orders and manages open positions."""

    def __init__(self, cfg: BotConfig):
        self.cfg = cfg

    def has_open_position(self) -> bool:
        positions = mt5.positions_get(symbol=self.cfg.symbol)
        if positions is None:
            return False
        return any(p.magic == self.cfg.magic for p in positions)

    @staticmethod
    def _select_filling_mode(symbol_info: mt5.SymbolInfo) -> int:
        """
        Pick an order-filling mode the symbol/broker actually supports.
        symbol_info.filling_mode is a bitmask of SYMBOL_FILLING_FOK / _IOC.
        Falling back blindly to IOC (as many templates do) causes silent
        "Unsupported filling mode" rejections on brokers that only allow FOK
        or RETURN, so we probe the mask and prefer IOC > FOK > RETURN.
        """
        mask = symbol_info.filling_mode
        if mask & mt5.SYMBOL_FILLING_IOC:
            return mt5.ORDER_FILLING_IOC
        if mask & mt5.SYMBOL_FILLING_FOK:
            return mt5.ORDER_FILLING_FOK
        return mt5.ORDER_FILLING_RETURN

    def send_order(
        self,
        direction: str,        # "BUY" or "SELL"
        price: float,
        sl: float,
        tp: float,
        volume: float,
        symbol_info: mt5.SymbolInfo,
    ) -> Optional[mt5.OrderSendResult]:
        order_type = mt5.ORDER_TYPE_BUY if direction == "BUY" else mt5.ORDER_TYPE_SELL

        digits = symbol_info.digits
        price = round(price, digits)
        sl = round(sl, digits)
        tp = round(tp, digits)

        payload = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": self.cfg.symbol,
            "volume": volume,
            "type": order_type,
            "price": price,
            "sl": sl,
            "tp": tp,
            "deviation": 10,
            "magic": self.cfg.magic,
            "comment": f"SMC Gold {direction}",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self._select_filling_mode(symbol_info),
        }

        result = mt5.order_send(payload)
        if result is None:
            log.error("order_send returned None. MT5 error: %s", mt5.last_error())
            return None

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            log.info(
                "[+] Order filled | %s %.2f lots @ %.5f | SL %.5f | TP %.5f",
                direction, volume, price, sl, tp,
            )
        else:
            log.warning(
                "[-] Order rejected | retcode=%d | %s", result.retcode, result.comment
            )
        return result

    def manage_break_even(self, tick: mt5.Tick) -> None:
        """Move SL to break-even once unrealised profit ≥ 1R."""
        positions = mt5.positions_get(symbol=self.cfg.symbol)
        if not positions:
            return

        for pos in positions:
            if pos.magic != self.cfg.magic:
                continue

            entry = pos.price_open
            current_sl = pos.sl
            risk = abs(entry - current_sl)
            be_level = entry  # break-even = entry price

            if pos.type == mt5.ORDER_TYPE_BUY:
                profit_r = (tick.bid - entry) / risk if risk > 0 else 0
                if profit_r >= self.cfg.be_trigger_r and current_sl < be_level:
                    self._modify_sl(pos.ticket, be_level)

            elif pos.type == mt5.ORDER_TYPE_SELL:
                profit_r = (entry - tick.ask) / risk if risk > 0 else 0
                if profit_r >= self.cfg.be_trigger_r and current_sl > be_level:
                    self._modify_sl(pos.ticket, be_level)

    @staticmethod
    def _modify_sl(ticket: int, new_sl: float) -> None:
        result = mt5.order_send({
            "action": mt5.TRADE_ACTION_SLTP,
            "position": ticket,
            "sl": float(new_sl),
        })
        if result and result.retcode == mt5.TRADE_RETCODE_DONE:
            log.info("Break-even applied on ticket %d | SL → %.5f", ticket, new_sl)
        else:
            log.warning("Break-even modification failed on ticket %d", ticket)


# ---------------------------------------------------------------------------
# Main agent
# ---------------------------------------------------------------------------
class GoldSmcAgent:
    """Orchestrates data → signal → risk → execution pipeline."""

    def __init__(self, cfg: Optional[BotConfig] = None):
        self.cfg = cfg or BotConfig()
        self.data = MarketData(self.cfg)
        self.signals = SignalEngine(self.cfg)
        self.risk = RiskManager(self.cfg)
        self.executor = Executor(self.cfg)
        self.last_bar_time: Optional[datetime] = None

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

        # ── 1. Break-even management (runs every tick) ───────────────
        self.executor.manage_break_even(tick)

        # ── 2. Do not stack positions ────────────────────────────────
        if self.executor.has_open_position():
            return

        # ── 3. Fetch and enrich execution bars ───────────────────────
        raw_df = self.data.get_execution_bars()
        if raw_df is None or raw_df.empty:
            return

        df = self.signals.enrich(raw_df)

        # ── 4. Candle-close guard (trade on confirmed bars only) ─────
        current_bar_time = df["time"].iloc[-1]
        if self.last_bar_time == current_bar_time:
            return
        self.last_bar_time = current_bar_time

        candle = df.iloc[-2]      # last *completed* bar
        atr = candle["atr"]

        if pd.isna(atr) or atr <= 0:
            log.debug("ATR not available on candle — skip.")
            return

        # ── 5. Multi-modal filters ────────────────────────────────────
        macro = self.data.get_macro_zones()
        bias, confidence = self.signals.news_bias(news_headlines)

        log.info(
            "Bar confirmed | ATR=%.4f | Bias=%s (%+d) | Spread=$%.4f",
            atr, bias, confidence, spread_usd,
        )

        account_info = mt5.account_info()
        if not account_info:
            log.warning("Could not fetch account info.")
            return

        # ── 6a. SHORT setup ──────────────────────────────────────────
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

        # ── 6b. LONG setup ───────────────────────────────────────────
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
            log.critical("Could not connect to MT5 — aborting.")
            return

        log.info("Bot running. Press Ctrl+C to stop.")
        try:
            while True:
                try:
                    self.run_once(news_feed)
                except Exception as exc:
                    log.exception("Unexpected error in pipeline: %s", exc)
                    # Attempt reconnect on unexpected failure
                    log.info("Attempting reconnect...")
                    mt5.shutdown()
                    if not self.connect():
                        log.critical("Reconnect failed — stopping.")
                        break
                time.sleep(self.cfg.loop_sleep_s)
        except KeyboardInterrupt:
            log.info("Shutdown requested by user.")
        finally:
            mt5.shutdown()
            log.info("MT5 connection closed.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    config = BotConfig(
        risk_percent=0.01,         # 1 % risk per trade — adjust with caution
        min_rr=3.0,
        atr_sl_multiplier=1.5,
        max_spread_usd=0.50,
        macro_proximity_usd=20.0,
    )

    # Replace with a live scraped headline feed in production
    sample_news = [
        "Hawkish Fed comments push yields higher, USD rallies",
        "Strong NFP data suggests rate hikes remain on the table",
    ]

    agent = GoldSmcAgent(cfg=config)
    agent.run(news_feed=sample_news)
