# Forex Gold SMC Bot

An MT5 trading agent for XAUUSD (Gold) that combines Smart Money Concepts
(SMC) price-action structure with ATR-based risk management and a
lightweight news-sentiment filter.

## Strategy

- **Structure**: Fair Value Gaps (FVG), Break of Structure (BoS), and swing
  high/low detection drive entry signals.
- **Risk**: Stop-loss distance is derived from ATR(14) rather than a fixed
  dollar buffer; position size is calculated from the symbol's
  `tick_value` / `tick_size` so it works across brokers and account
  currencies.
- **Confluence filters**: Trades only fire near macro support/resistance
  zones and when a weighted news-sentiment score agrees with the trade
  direction.
- **Trade management**: Stop-loss is moved to break-even once a position
  reaches 1R in profit.

## Files

- [`gold_smc_bot.py`](gold_smc_bot.py) — the full agent (data, signal,
  risk, and execution layers, plus the main run loop).

## Requirements

- Python 3.10+
- `MetaTrader5`, `numpy`, `pandas`
- A running MT5 terminal with an account (demo recommended) logged in

```bash
pip install MetaTrader5 numpy pandas
```

## Usage

```bash
python gold_smc_bot.py
```

Configuration (risk %, ATR multiplier, minimum RR, spread cap, etc.) is
controlled via the `BotConfig` dataclass at the top of `gold_smc_bot.py`.
The bundled `sample_news` headlines in the entry point are a placeholder —
wire in a live news feed for production use.

## Disclaimer

This is a template for a live-trading agent. Trading leveraged instruments
like XAUUSD carries a high risk of loss. Test thoroughly on a demo account
before considering live use, and never risk capital you can't afford to
lose.
