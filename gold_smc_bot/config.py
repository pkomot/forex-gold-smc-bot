"""Configuration for the trading side of the agent (data/signal/risk/execution).

Kept separate from ``guardrails.GuardrailConfig`` so the guardrail/handoff
layer has zero dependency on the MetaTrader5 package and can be unit
tested without a broker terminal installed.
"""

from dataclasses import dataclass, field

import MetaTrader5 as mt5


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
