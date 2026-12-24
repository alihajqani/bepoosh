"""SQLite storage: accounts, wallets (toman), jobs and payments. No photo is ever stored here.

An account is one person on one messenger (terms, last photo). A wallet (table `users`) is one phone number:
money, free tries, referral, block. An account starts with a wallet of its own, which is merged into the wallet
of its phone number when the phone is shared. Every method takes an account id and finds the wallet itself;
a wallet's id is the id of its first account, so it can be passed the same way.

Money is kept in toman as integers; Bale invoices use rial (x10), converted only at the edge."""
from .jobs import Jobs
from .payments import Payments
from .reports import Reports
from .samples import Samples


class DB(Jobs, Payments, Reports, Samples):
    """The whole store. Each parent holds one topic; `base.Base` holds the connection they share."""


__all__ = ["DB"]
