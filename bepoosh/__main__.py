"""Run: python -m bepoosh          start the bot
        python -m bepoosh try PERSON GARMENT OUT   try the AI on two local files (no Bale needed)"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from . import config, images
from .ai import Provider, ProviderError
from .bale import Bale
from .bot import Bot
from .db import DB


def provider(cfg: config.Config) -> Provider:
    return Provider(cfg.avalai_key, cfg.avalai_base, cfg.image_model, cfg.vision_model, rpm=cfg.avalai_rpm)


def try_files(person: str, garment: str, out: str) -> int:
    cfg = config.load()
    if not cfg.avalai_key:
        print("AVALAI_API_KEY is missing: not verified, nothing was sent.")
        return 2
    ai = provider(cfg)
    p, g = images.prepare(Path(person).read_bytes()), images.prepare(Path(garment).read_bytes())
    try:
        verdict = ai.check(p, g)
        print("check:", verdict)
        if not verdict.ok:
            return 1
        result = ai.try_on(p, g)
        Path(out).write_bytes(result.image)
        print(f"cost: check {verdict.cost.toman} toman, try-on {result.cost.toman} toman (AvalAI estimate)")
    except ProviderError as error:
        print("provider error:", error)
        return 1
    print("saved", out)
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if len(sys.argv) == 5 and sys.argv[1] == "try":
        return try_files(*sys.argv[2:])
    cfg = config.load()
    missing = [n for n, v in (("BALE_TOKEN", cfg.bale_token), ("AVALAI_API_KEY", cfg.avalai_key)) if not v]
    if missing:
        print("Missing in .env:", ", ".join(missing))
        return 2
    if not cfg.wallet_token:
        logging.warning("BALE_WALLET_TOKEN is empty: buying is switched off")
    bale = Bale(cfg.bale_token, cfg.bale_base)
    me = bale.call("getMe")
    logging.info("connected as @%s", me.get("username"))
    db = DB(cfg.db_path, cfg.free_trials, cfg.commission_percent, cfg.commission_days, cfg.shop_user_limit)
    Bot(cfg, bale, db, provider(cfg), me.get("username", "")).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
