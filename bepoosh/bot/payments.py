"""The wallet page, invoices, and money that arrives."""
from __future__ import annotations

from .. import texts
from .base import Base
from .menu import button


class Payments(Base):
    def show_wallet(self, user_id: int, intro: str | None = None) -> None:
        user, price, on = self.db.user(user_id), self.cfg.price_toman, bool(self.cfg.wallet_token)
        elsewhere = None if on else self.pay_elsewhere(texts.BTN_TOPUP_BALE)
        text = texts.wallet(user["free"], user["balance"], price, on, self.cfg.support_contact, bool(elsewhere))
        if intro:
            text = intro + "\n\n" + text
        rows = [[button(texts.topup_label(t, price), f"topup:{i}")]
                for i, t in enumerate(self.cfg.topups)] if on else elsewhere
        self.api.send(user_id, text, rows)

    def maybe_offer_buy(self, user_id: int) -> None:
        user = self.db.user(user_id)
        if user["free"] == 0 and user["balance"] < self.cfg.price_toman and not self.db.sponsored(user_id):
            self.show_wallet(user_id, texts.no_credit(self.cfg.price_toman))

    def pay_elsewhere(self, label: str) -> list | None:
        """A button to the bot that takes payments, when this one does not."""
        link = self.hub.pay_link(self.platform)
        return [[{"text": label, "url": link}]] if link else None

    def send_invoice(self, user_id: int, index: int) -> None:
        if not self.cfg.wallet_token or not 0 <= index < len(self.cfg.topups):
            return self.api.send(user_id, texts.buy_off(self.cfg.support_contact))
        toman, price = self.cfg.topups[index], self.cfg.price_toman
        payload, rial = self.db.new_order(user_id, toman)
        self.ask_payment(user_id, texts.TOPUP_TITLE, texts.topup_description(toman, price), payload, rial)

    def ask_payment(self, user_id: int, title: str, description: str, payload: str, rial: int) -> None:
        if self.cfg.test_topup:  # Bale lets only the bot's owner pay with a test token
            return self.on_paid(user_id, {"invoice_payload": payload, "total_amount": rial,
                                          "telegram_payment_charge_id": f"test:{payload}",
                                          "provider_payment_charge_id": "test"})
        self.api.invoice(chat_id=user_id, title=title, description=description, payload=payload,
                         provider_token=self.cfg.wallet_token, prices=[{"label": title, "amount": rial}])

    def on_pre_checkout(self, query: dict) -> None:
        user_id = self.account(query["from"]["id"])
        ok = self.db.order_matches(query.get("invoice_payload", ""), user_id, query.get("total_amount", -1))
        blocked = self.db.user(user_id)["blocked"]
        ok = ok and not blocked
        self.api.call("answerPreCheckoutQuery", pre_checkout_query_id=query["id"], ok=ok,
                      error_message=None if ok else texts.BLOCKED if blocked else texts.CHECKOUT_REFUSED,
                      timeout=4, retries=1)

    def on_paid(self, user_id: int, payment: dict) -> None:
        charge = payment.get("telegram_payment_charge_id") or payment.get("provider_payment_charge_id")
        if not charge:
            return self.payment_alert(user_id, payment, "has no charge id")
        toman = self.db.pay(charge, payment.get("invoice_payload", ""), user_id,
                            payment.get("total_amount", 0), payment.get("provider_payment_charge_id", ""))
        if toman is None:
            return  # the same update arrived twice
        if toman == 0:
            return self.payment_alert(user_id, payment, "matches no order")
        order = self.db.order(payment.get("invoice_payload", ""))
        if order["shop"]:
            return self.api.send(user_id, texts.plan_paid(order["tries"], self.cfg.test_topup))
        user = self.db.user(user_id)
        self.api.send(user_id, texts.paid_ok(toman, user["balance"], self.cfg.price_toman,
                                             self.cfg.test_topup))

    def payment_alert(self, user_id: int, payment: dict, problem: str) -> None:
        """Someone paid and got nothing: tell both sides. Each payment has its own alert key, so none is muted."""
        charge = payment.get("telegram_payment_charge_id") or payment.get("provider_payment_charge_id")
        self.alert(f"payment:{user_id}:{charge}", f"payment {charge} of user {user_id} {problem}: {payment}")
        self._safe_send(user_id, texts.payment_problem(self.cfg.support_contact))
