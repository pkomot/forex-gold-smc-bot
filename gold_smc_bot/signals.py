"""Signal layer — technical indicators, SMC structure, and news bias."""

import pandas as pd

from .config import BotConfig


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
