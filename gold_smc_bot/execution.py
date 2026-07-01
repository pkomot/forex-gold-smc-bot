"""Execution layer — sends orders, manages open positions, reports closed trades."""

import logging
from datetime import datetime
from typing import Optional

import MetaTrader5 as mt5

from .config import BotConfig

log = logging.getLogger("GoldSMC.execution")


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

    def get_closed_trade_profits(self, since: datetime, until: datetime) -> list[float]:
        """
        Profit of each closing deal for this agent's magic number in the
        given window. Used by the guardrail layer to track consecutive
        losses and daily P&L without touching open-position state.
        """
        deals = mt5.history_deals_get(since, until)
        if not deals:
            return []
        return [
            d.profit for d in deals
            if d.magic == self.cfg.magic and d.entry == mt5.DEAL_ENTRY_OUT
        ]
