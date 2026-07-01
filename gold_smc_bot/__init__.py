"""Gold SMC Execution Agent — MT5 trading bot for XAUUSD.

Combines Smart Money Concepts structure, ATR-based risk management, a
news-sentiment filter, and a guardrail/handoff layer that halts new trades
and escalates to a human when risk limits are breached.

DISCLAIMER: This is a template for a live-trading agent. Trading leveraged
instruments like XAUUSD carries a high risk of loss. Test thoroughly on a
demo account before considering live use, and never risk capital you can't
afford to lose.

This package intentionally does not import its submodules eagerly: `agent`,
`data`, `signals`, `risk`, and `execution` require MetaTrader5/pandas/numpy,
while `guardrails` and `handoff` are dependency-free and importable/testable
on their own, e.g. `from gold_smc_bot.guardrails import GuardrailManager`.
"""
