"""One integer names one account on one messenger: a Bale id as it is, a Telegram id with a minus sign.

Private chats have positive ids on both, so the two can never collide and old Bale rows stay valid.
Only `messenger/client.py` (sending) and `Bot.account` (receiving) convert; everything between uses these integers.
"""
from __future__ import annotations

BALE, TELEGRAM = "bale", "telegram"


def account_id(platform: str, raw: int) -> int:
    return -raw if platform == TELEGRAM else raw


def platform_of(account: int) -> str:
    return TELEGRAM if account < 0 else BALE


def raw_id(account: int) -> int:
    return abs(account)
