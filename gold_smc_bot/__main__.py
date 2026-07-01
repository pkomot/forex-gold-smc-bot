"""Entry point: python -m gold_smc_bot"""

import logging

from .agent import GoldSmcAgent
from .config import BotConfig
from .guardrails import GuardrailConfig

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


def main() -> None:
    config = BotConfig(
        risk_percent=0.01,         # 1 % risk per trade — adjust with caution
        min_rr=3.0,
        atr_sl_multiplier=1.5,
        max_spread_usd=0.50,
        macro_proximity_usd=20.0,
    )

    guardrail_config = GuardrailConfig(
        max_daily_loss_percent=0.03,
        max_drawdown_percent=0.10,
        max_consecutive_losses=4,
    )

    # Replace with a live scraped headline feed in production
    sample_news = [
        "Hawkish Fed comments push yields higher, USD rallies",
        "Strong NFP data suggests rate hikes remain on the table",
    ]

    agent = GoldSmcAgent(cfg=config, guardrail_cfg=guardrail_config)
    agent.run(news_feed=sample_news)


if __name__ == "__main__":
    main()
