# Gold SMC Execution Agent

An automated **MetaTrader 5 (MT5)** trading agent for **XAUUSD (gold)** that combines Smart Money Concepts (SMC) market structure, ATR-based risk management, and a lightweight news-sentiment filter into a single execution pipeline.

> **Disclaimer:** This is a template for a live-trading agent. Trading leveraged instruments like XAUUSD carries a high risk of loss. Test thoroughly on a demo account before considering live use, and never risk capital you can't afford to lose. Nothing here is financial advice.

## What it does

The bot runs a continuous loop and, on each confirmed candle, checks whether price action, market structure, and news bias line up for a high-conviction trade. If they do, it sizes and places the order through MT5. It trades both directions:

- **Short** — a bearish Fair Value Gap and a bearish Break of Structure coincide with a bearish news bias near macro resistance.
- **Long** — a bullish Fair Value Gap and a bullish Break of Structure coincide with a bullish news bias near macro support.

## Design highlights

- ATR-based dynamic stops (stop-loss = swing ± 1.5 × ATR) rather than fixed-dollar buffers.
- Minimum 3:1 reward-to-risk filter before any order is placed.
- Weighted, multi-signal news scorer with a configurable confidence threshold.
- Break-even trailing: the stop-loss is moved to entry once a position is 1R in profit.
- Risk-based position sizing derived from the symbol's `tick_value / tick_size`, so it works across brokers and account currencies.
- Order prices rounded to the symbol's tick size / digits, with the order-filling mode (IOC / FOK / RETURN) chosen from what the broker actually supports.
- MT5 auto-reconnect with exponential back-off, plus a duplicate-position guard keyed on the magic number.
- Clean separation of concerns across data, signal, risk, and execution layers.

## How it works (pipeline)

`MarketData` → `SignalEngine` → `RiskManager` → `Executor`, orchestrated by `GoldSmcAgent`:

1. **MarketData** — fetches ticks, symbol info, execution-timeframe bars (M5), and daily macro support/resistance zones from MT5.
2. **SignalEngine** — computes ATR (Wilder's smoothing), swing highs/lows, bullish/bearish Fair Value Gaps, Break of Structure, and a headline-based news bias.
3. **RiskManager** — sizes the lot from `balance × risk%` and validates the reward-to-risk ratio.
4. **Executor** — sends the order, manages break-even stops, and prevents stacking positions.

## Requirements

- Windows with a running **MetaTrader 5** terminal (the `MetaTrader5` package connects to the local terminal).
- Python 3.9+ (uses built-in generic type hints such as `list[str]`).
- Python packages: `MetaTrader5`, `numpy`, `pandas`.

```bash
pip install MetaTrader5 numpy pandas
```

> There is no `requirements.txt` in the repo yet, so install the three dependencies manually.

## Usage

Open MT5 and log into your (demo) account, then run:

```bash
python gold_smc_bot.py
```

By default the script starts the agent with a small in-memory sample headline feed and 1% risk per trade. Press `Ctrl+C` to stop — the MT5 connection is closed cleanly on exit.

### Configuration

All tunable parameters live in the `BotConfig` dataclass at the top of `gold_smc_bot.py`:

| Parameter | Default | Purpose |
| --- | --- | --- |
| `symbol` | `XAUUSD` | Traded instrument |
| `risk_percent` | `0.01` | Risk per trade (1% of balance) |
| `execution_tf` | M5 | Execution timeframe |
| `atr_period` | `14` | ATR lookback |
| `atr_sl_multiplier` | `1.5` | Stop-loss distance in ATR multiples |
| `min_rr` | `3.0` | Minimum reward-to-risk to fire a trade |
| `max_spread_usd` | `0.50` | Hard spread cap (USD) |
| `be_trigger_r` | `1.0` | Move stop to break-even after this many R of profit |
| `news_confidence_threshold` | `1` | Net headline score needed to act on a bias |

The news scorer matches headlines against bullish/bearish keyword lists (also in `BotConfig`) — for example "rate cut", "dovish", and "safe haven demand" score bullish for gold, while "rate hike", "hawkish", and "strong nfp" score bearish.

## Notes and limitations

- **The news feed is a stub.** The entry point passes a hard-coded `sample_news` list; replace it with a live headline feed for real use.
- **Windows / MT5 only.** The `MetaTrader5` package requires a running MT5 terminal.
- Educational template — not a guaranteed-profitable strategy, and not financial advice.

## License

No license file is currently included in this repository.
