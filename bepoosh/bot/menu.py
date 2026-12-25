"""Buttons: the keyboard at the bottom of the chat and the help message."""
from __future__ import annotations

from .. import texts
from ..accounts import TELEGRAM
from .base import Base


def button(text: str, data: str) -> dict:
    return {"text": text, "callback_data": data}


SUPPORT = [button(texts.M_SUPPORT, "support")]  # a row of buttons, under messages about a problem


class Menu(Base):
    def menu_rows(self, user_id: int) -> list:
        rows = [[texts.M_ME, texts.M_ITEM], [texts.M_WALLET, texts.M_DELETE], [texts.M_SUPPORT, texts.M_HELP]]
        extra = [texts.M_SHOP] if self.db.shops(user_id) else []
        if self.is_admin(user_id):
            extra.append(texts.M_PANEL)
        return rows[:-1] + [rows[-1] + extra]

    def keyboard(self, user_id: int) -> dict:
        return self.bottom_keyboard([[{"text": label} for label in row] for row in self.menu_rows(user_id)])

    def bottom_keyboard(self, rows: list) -> dict:
        # Without this Telegram stretches the buttons over half the screen; Bale does not document it.
        return {"keyboard": rows, **({"resize_keyboard": True} if self.platform == TELEGRAM else {})}

    def send_menu(self, user_id: int) -> None:
        """One message carries one markup: the first sets the bottom keyboard, the second has inline buttons."""
        self.api.send(user_id, texts.MENU_READY, markup=self.keyboard(user_id))
        self.api.send(user_id, texts.HELP, [
            [button(label, "cmd:" + texts.MENU_COMMANDS[label]) for label in row]
            for row in self.menu_rows(user_id)])
