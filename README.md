# Forex Gold SMC Bot

An MT5 trading agent for XAUUSD (Gold) that combines Smart Money Concepts
(SMC) price-action structure with ATR-based risk management, a lightweight
news-sentiment filter, and a guardrail/handoff layer that halts trading and
escalates to a human when risk limits are breached.

## Strategy

- **Structure**: Fair Value Gaps (FVG), Break of Structure (BoS), and swing
  high/low detection drive entry signals.
- **Risk (per-trade)**: Stop-loss distance is derived from ATR(14) rather
  than a fixed dollar buffer; position size is calculated from the symbol's
  `tick_value` / `tick_size` so it works across brokers and account
  currencies.
- **Confluence filters**: Trades only fire near macro support/resistance
  zones and when a weighted news-sentiment score agrees with the trade
  direction.
- **Trade management**: Stop-loss is moved to break-even once a position
  reaches 1R in profit.
- **Guardrails (account-level)**: independent circuit-breakers that halt
  *new* order placement — they never touch positions already open — when:
  - daily loss exceeds `max_daily_loss_percent`
  - drawdown from the equity peak exceeds `max_drawdown_percent`
  - consecutive losing trades reach `max_consecutive_losses`
  - the current time is outside `trading_start_hour_utc`–`trading_end_hour_utc`
  - a kill-switch file (default `HALT`) is present in the working directory
- **Handoff**: the first time a guardrail trips, the agent writes a record
  to `handoff_log.jsonl` and logs a `CRITICAL` alert, then keeps skipping
  new entries every cycle until a human calls
  `GuardrailManager.reset_halt()`. Existing open positions keep their SL/TP
  and break-even management the whole time.

## Project layout

```
gold_smc_bot/
  __init__.py     # package docstring only — submodules are imported directly
  __main__.py     # entry point: python -m gold_smc_bot
  config.py       # BotConfig — data/signal/risk/execution parameters
  data.py         # MarketData — MT5 tick/bar/macro-zone fetching
  signals.py      # SignalEngine — ATR, FVG, BoS, swing points, news bias
  risk.py         # RiskManager — lot sizing and RR validation
  guardrails.py   # GuardrailConfig/GuardrailManager — account-level circuit breakers
  handoff.py      # Notifier/HandoffCoordinator — human escalation
  execution.py    # Executor — order placement, break-even, closed-trade history
  agent.py        # GoldSmcAgent — wires the pipeline together
tests/
  test_guardrails.py  # unit tests for the circuit breakers (no MT5 needed)
  test_handoff.py     # unit tests for escalation/logging (no MT5 needed)
```

`guardrails.py` and `handoff.py` have no dependency on MetaTrader5, pandas,
or numpy, so they can be unit tested (and reasoned about) in any Python
environment, including this one. The rest of the package requires a real
MT5 terminal to run.

## Requirements

- Python 3.10+
- `MetaTrader5`, `numpy`, `pandas` (see `requirements.txt`)
- A running MT5 terminal with an account (demo recommended) logged in

```bash
pip install -r requirements.txt
```

## Usage

```bash
python -m gold_smc_bot
```

Configuration is controlled via two dataclasses passed into `GoldSmcAgent`,
both set up in `gold_smc_bot/__main__.py`:

- `BotConfig` — risk %, ATR multiplier, minimum RR, spread cap, timeframes, etc.
- `GuardrailConfig` — daily loss / drawdown / consecutive-loss limits,
  trading-hours window, kill-switch file path.

The bundled `sample_news` headlines in `__main__.py` are a placeholder —
wire in a live news feed for production use.

### Clearing a halt

When a guardrail trips, the bot stops opening new trades and appends an
event to `handoff_log.jsonl`. After reviewing the situation, clear it with:

```python
from gold_smc_bot.guardrails import GuardrailConfig, GuardrailManager

GuardrailManager(GuardrailConfig()).reset_halt()
```

Or simply delete `guardrail_state.json` (and the `HALT` file, if that's what
tripped it) to start fresh.

## Tests

```bash
python -m unittest discover -s tests -v
```

## Disclaimer

This is a template for a live-trading agent. Trading leveraged instruments
like XAUUSD carries a high risk of loss. Test thoroughly on a demo account
before considering live use, and never risk capital you can't afford to
lose.
