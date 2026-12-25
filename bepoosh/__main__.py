"""Run: python -m bepoosh          start the bot
        python -m bepoosh try PERSON GARMENT OUT   try the AI on two local files (no Bale needed)"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from . import config
from .accounts import TELEGRAM
from .ai.first_look import weak_spot
from .ai.framing import View, hide_face
from .ai.photos import prepare
from .ai.provider import Provider
from .ai.replies import ProviderError
from .bot import Bot, run_all
from .db import DB
from .messenger import Hub, Messenger
from .messenger.relay import Relay


def provider(cfg: config.Config) -> Provider:
    return Provider(cfg.avalai_key, cfg.avalai_base, cfg.image_model, cfg.vision_model, rpm=cfg.avalai_rpm,
                    picture_credit=cfg.avalai_min_credit)


def try_files(person: str, garment: str, out: str) -> int:
    cfg = config.load()
    if not cfg.avalai_keys:
        print("AVALAI_API_KEY is missing: not verified, nothing was sent.")
        return 2
    ai = provider(cfg)
    p, g = prepare(Path(person).read_bytes()), prepare(Path(garment).read_bytes())
    try:
        body, item = ai.check_person(p), ai.check_item(g)
        for name, photo, check in (("person", p, body), ("item", g, item)):
            print(f"{name}: {check.problem}, advice: {check.advice or weak_spot(photo) or 'none'}, box: {check.box}")
        if "ok" != body.problem or "ok" != item.problem:
            return 1
        view, g = View(p, body.box), hide_face(g, item.face)
        result = ai.try_on(view.photo, g, view.body, item)
        Path(out).write_bytes(view.put_back(result.image))
        found, extra = ai.flaws(view.photo, result.image, g, view.body)
        print("quality:", ", ".join(found) or "nothing wrong found")
        print(f"cost: check {(body.cost + item.cost).toman} toman, try-on {result.cost.toman} toman, "
              f"quality {extra.toman} toman (AvalAI estimate)")
    except ProviderError as error:
        print("provider error:", error)
        return 1
    print("saved", out)
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if len(sys.argv) == 5 and sys.argv[1] == "try":
        return try_files(*sys.argv[2:])
    if len(sys.argv) > 1:  # a mistyped command must not start a second copy of the live bots
        print(__doc__)
        return 2
    cfg = config.load()
    missing = [n for n, v in (("BALE_TOKEN or TELEGRAM_TOKEN", cfg.bale_token or cfg.telegram_token),
                              ("AVALAI_API_KEY", cfg.avalai_keys)) if not v]
    if missing:
        print("Missing in .env:", ", ".join(missing))
        return 2
    if not cfg.wallet_token:
        logging.warning("BALE_WALLET_TOKEN is empty: buying is switched off")
    db = DB(cfg.db_path, cfg.free_trials, cfg.commission_percent, cfg.commission_days, cfg.shop_user_limit)
    ai, hub, bots = provider(cfg), Hub(), []
    if cfg.bale_token:
        bots.append(Bot(cfg, Messenger(cfg.bale_token, cfg.bale_base), db, ai, "", hub=hub))
    if cfg.telegram_token:
        relay = cfg.telegram_relay_url and Relay(cfg.telegram_relay_url, cfg.telegram_gateway_secret,
                                                 cfg.telegram_relay_port)
        client = Messenger(cfg.telegram_token, cfg.telegram_base, cfg.telegram_proxy,
                           cfg.telegram_gateway_secret, relay)
        bots.append(Bot(config.for_telegram(cfg), client, db, ai, "", TELEGRAM, hub))
    ai.keys.report = bots[0].alert
    run_all(bots)
    return 0


if __name__ == "__main__":
    sys.exit(main())
