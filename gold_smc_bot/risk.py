"""Risk layer — per-trade position sizing and RR validation.

This is distinct from ``guardrails.py``: this module sizes and validates a
single trade; guardrails decide whether the agent is allowed to place any
new trade at all this cycle.
"""

import logging

import numpy as np
import MetaTrader5 as mt5

from .config import BotConfig

log = logging.getLogger("GoldSMC.risk")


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
