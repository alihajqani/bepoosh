"""Settings, read from the environment and an optional .env file."""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

from .accounts import TELEGRAM, account_id
from .ai.keys import split_keys


@dataclass(frozen=True)
class Config:
    bale_token: str = ""
    wallet_token: str = ""
    avalai_key: str = ""  # one key, or several separated by commas
    admin_id: int | None = None
    support_contact: str = ""
    image_model: str = "gemini-3.1-flash-lite-image"
    vision_model: str = "gemini-3.1-flash-lite"
    price_toman: int = 25_000  # what one try-on costs the user
    topups: tuple[int, ...] = (50_000, 100_000, 200_000)  # wallet top-up amounts, toman
    commission_percent: int = 20  # of what a referred user tops up
    commission_days: int = 180  # counted from the day the user arrived
    payout_min: int = 200_000
    shop_plans: tuple[tuple[int, int], ...] = ((100, 2_000_000), (300, 5_400_000))  # (try-ons, toman) per 30 days
    shop_user_limit: int = 3  # sponsored try-ons one customer may use per plan period
    avalai_rpm: int = 5  # requests per minute AvalAI allows one account (0 = no limit)
    avalai_min_credit: int = 15_000  # toman a key must have before it is asked for a picture
    free_trials: int = 1
    daily_free_limit: int = 50
    daily_user_attempts: int = 30
    share_reward: int = 5_000  # toman for letting the team see a bad result, once a day per phone number
    workers: int = 4
    db_path: str = "data/bepoosh.sqlite3"
    bale_base: str = "https://tapi.bale.ai"
    avalai_base: str = "https://api.avalai.ir/v1"
    telegram_token: str = ""  # empty = no Telegram bot
    telegram_admin_id: int | None = None
    telegram_support: str = ""
    telegram_base: str = "https://api.telegram.org"
    telegram_proxy: str = ""
    telegram_gateway_secret: str = ""  # for deploy/telegram-gateway.js, when telegram_base points to it
    telegram_relay_url: str = ""  # https address where the gateway fetches and leaves photos (messenger/relay.py)
    telegram_relay_port: int = 8021  # where nginx passes them on to
    test_topup: bool = False  # top-ups cost nothing; only with a WALLET-TEST token

    @property
    def avalai_keys(self) -> tuple[str, ...]:
        return split_keys(self.avalai_key)


def for_telegram(config: Config) -> Config:
    """The same settings as the Telegram bot sees them. It takes no payments: people top up in Bale."""
    admin = config.telegram_admin_id
    return replace(config, admin_id=account_id(TELEGRAM, admin) if admin else None, wallet_token="",
                   test_topup=False, support_contact=config.telegram_support)


def parse_topups(text: str) -> tuple[int, ...]:
    amounts = []
    for item in text.split(","):
        item = item.strip()
        if not item.isdigit() or not int(item):
            raise ValueError(f"TOPUPS: expected whole toman amounts, got {item!r}")
        amounts.append(int(item))
    return tuple(amounts)


def parse_plans(text: str) -> tuple[tuple[int, int], ...]:
    plans = []
    for item in text.split(","):
        tries, sep, toman = item.strip().partition(":")
        if not sep or not tries.isdigit() or not toman.isdigit() or not int(tries) or not int(toman):
            raise ValueError(f"SHOP_PLANS: expected tries:toman, got {item!r}")
        plans.append((int(tries), int(toman)))
    return tuple(plans)


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("\"'")
    return values


def check_ranges(config: Config) -> None:
    """Stop at start on a value that would give try-ons away, pay shops more than they bring, or crash later."""
    at_least = {"PRICE_TOMAN": 1, "WORKERS": 1, "COMMISSION_PERCENT": 0, "COMMISSION_DAYS": 0, "PAYOUT_MIN": 0,
                "SHOP_USER_LIMIT": 0, "AVALAI_RPM": 0, "FREE_TRIALS": 0, "DAILY_FREE_LIMIT": 0,
                "DAILY_USER_ATTEMPTS": 0, "SHARE_REWARD": 0,
                "AVALAI_MIN_CREDIT": 0}
    for name, low in at_least.items():
        if getattr(config, name.lower()) < low:
            raise ValueError(f"{name}: must be {low} or more")
    if config.commission_percent > 100:
        raise ValueError("COMMISSION_PERCENT: must be 100 or less")
    if config.telegram_gateway_secret and not config.telegram_base.startswith("https://"):
        raise ValueError("TELEGRAM_API_BASE: must be the https:// address of the gateway when it has a secret")
    if config.telegram_relay_url and not (config.telegram_relay_url.startswith("https://")
                                          and config.telegram_gateway_secret):
        raise ValueError("TELEGRAM_RELAY_URL: must be an https:// address, and needs TELEGRAM_GATEWAY_SECRET")
    if config.test_topup and not config.wallet_token.startswith("WALLET-TEST"):
        raise ValueError("TEST_TOPUP: gives credit for free, so it needs a WALLET-TEST token in BALE_WALLET_TOKEN")


def load(env_file: str = ".env") -> Config:
    env = {**read_env_file(Path(env_file)), **os.environ}
    get = lambda key, default: env.get(key) or default  # noqa: E731  (empty means default)
    config = Config(
        bale_token=get("BALE_TOKEN", ""),
        wallet_token=get("BALE_WALLET_TOKEN", ""),
        avalai_key=get("AVALAI_API_KEY", ""),
        admin_id=int(env["ADMIN_ID"]) if env.get("ADMIN_ID") else None,
        support_contact=get("SUPPORT_CONTACT", ""),
        image_model=get("IMAGE_MODEL", Config.image_model),
        vision_model=get("VISION_MODEL", Config.vision_model),
        price_toman=int(get("PRICE_TOMAN", str(Config.price_toman))),
        topups=parse_topups(get("TOPUPS", "50000,100000,200000")),
        commission_percent=int(get("COMMISSION_PERCENT", "20")),
        commission_days=int(get("COMMISSION_DAYS", "180")),
        payout_min=int(get("PAYOUT_MIN", "200000")),
        shop_plans=parse_plans(get("SHOP_PLANS", "100:2000000,300:5400000")),
        shop_user_limit=int(get("SHOP_USER_LIMIT", "3")),
        avalai_rpm=int(get("AVALAI_RPM", str(Config.avalai_rpm))),
        avalai_min_credit=int(get("AVALAI_MIN_CREDIT", str(Config.avalai_min_credit))),
        free_trials=int(get("FREE_TRIALS", "1")),
        daily_free_limit=int(get("DAILY_FREE_LIMIT", "50")),
        daily_user_attempts=int(get("DAILY_USER_ATTEMPTS", "30")),
        share_reward=int(get("SHARE_REWARD", str(Config.share_reward))),
        workers=int(get("WORKERS", "4")),
        db_path=get("DB_PATH", Config.db_path),
        bale_base=get("BALE_API_BASE", Config.bale_base).rstrip("/"),
        avalai_base=get("AVALAI_API_BASE", Config.avalai_base).rstrip("/"),
        telegram_token=get("TELEGRAM_TOKEN", ""),
        telegram_admin_id=int(env["TELEGRAM_ADMIN_ID"]) if env.get("TELEGRAM_ADMIN_ID") else None,
        telegram_support=get("TELEGRAM_SUPPORT_CONTACT", ""),
        telegram_base=get("TELEGRAM_API_BASE", Config.telegram_base).rstrip("/"),
        telegram_proxy=get("TELEGRAM_PROXY", ""),
        telegram_gateway_secret=get("TELEGRAM_GATEWAY_SECRET", ""),
        telegram_relay_url=get("TELEGRAM_RELAY_URL", ""),
        telegram_relay_port=int(get("TELEGRAM_RELAY_PORT", str(Config.telegram_relay_port))),
        test_topup=get("TEST_TOPUP", "0") == "1",
    )
    check_ranges(config)
    return config
