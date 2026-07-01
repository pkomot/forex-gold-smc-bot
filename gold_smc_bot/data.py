"""Data layer — fetches and structures raw MT5 market data."""

import logging
from typing import Optional

import MetaTrader5 as mt5
import numpy as np
import pandas as pd

from .config import BotConfig

log = logging.getLogger("GoldSMC.data")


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
