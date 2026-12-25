# Bepoosh: paid virtual try-on bot for Bale and Telegram

One Python process: a polling thread per messenger, AI jobs in thread pools, one SQLite database. Real people
pay real money here, on phones, in Persian. Setup, flow, prices and what is still unverified: [README.md](README.md).

## Commands

- `python3 -m pytest -q`: whole suite, a few seconds, no network and no keys. Run it before saying a change is done.
- `python3 -m bepoosh try person.jpg garment.jpg out.png`: calls the paid AI. Costs about 10,000 toman; ask first.
- `python3 -m bepoosh`: starts the live bots with the tokens in `.env`. Ask first, and never run two copies.

## Where things go

- `bot/`: what happens on a message, one topic per file. Each file has a class that inherits `bot/base.py` and the
  parts it calls; `bot/bot.py` joins them and decides which part answers. Put new work in its topic's file.
- `db/`: the only place that touches SQL, joined the same way in `db/__init__.py`. A new column goes in
  `ADDED_COLUMNS` in `db/schema.py` (existing databases are upgraded on start), not in `SCHEMA`.
- `ai/`: the picture. `first_look.py` judges a photo before any picture is made; `fitting.py` runs one try-on;
  `provider.py` and `keys.py` (AvalAI keys and their credit) are its only files that touch the network.
- `messenger/`: `client.py` talks to Bale and Telegram; `hub.py` is what the bots share: links, alerts, sending to
  the other messenger; `relay.py` is the door where the Telegram gateway fetches and leaves photos.
- `texts.py` is the only place with Persian text for users. Keep dependencies to `requests` and `Pillow`.
- `tests/helpers.py`: the pretend messenger and AI, and shortcuts like `consent` and `top_up`. Tests never import
  from each other.

## Accounts and wallets

- An account id is one integer: a Bale id as it is, a Telegram id negative (`accounts.py`). Raw ids are converted only
  on arrival (`Bot.account`) and on sending (`messenger/client.py`).
- Wallet = phone number (table `users`); account = one person on one messenger (table `accounts`). `DB` methods take an
  account id and find the wallet with `_wallet()`; never write `WHERE user_id=?` with an account id.
- Sharing a phone opens the money behind it. Never loosen the proof in `Bot.on_contact`.
- A new table that points at a wallet must be added to `DB._merge()`.

## Money rules

- Integer toman everywhere; rial (x10) only in Bale invoices.
- Reserve before the work, keep the charge only after the photo is delivered, give it back on every other path.
- A balance changes only together with its record (`payments`, `grants` or `jobs`), in one `_tx()`. `DB.unbalanced()`
  checks this every hour; a new kind of movement must be added there too.
- A customer who goes on after our warning pays for the picture, good or not. What is never sent is never charged.
- Bale can send an update twice. Anything that adds money needs a unique key, like `payments.charge_id`.

## Before calling a change done

For each way it can fail (timeout, repeat, crash halfway, refused by Bale or AvalAI), answer three questions:

1. What state is left? Nothing lost, doubled or stuck in `running`.
2. What does the person see? Never silence, and never a claim we have not checked ("your payment was recorded").
3. What can they do next? Retry, fix the input, or contact support.

Handle it when it takes a few lines, and add a test for it in `tests/test_failures.py`. Keep the size of the
safeguard in line with the risk: no queue, cache or framework without a measured need.
Fix the cause, not the first symptom, and check whether the same cause exists elsewhere.

Business rules (price, commission, refunds, limits, what is kept about a user) are the owner's decision: ask.

## Persian users

- "Today" is Tehran's day (`day_start()`). Numbers shown to users go through `texts.fa()`.
- Accept Persian, Arabic and Latin digits in input.
- Users see plain words: no ids, status codes or English errors. Admin alerts may be technical.

## Data and secrets

- Never print, copy or commit `.env`, `data/`, `results/` or `test_images/`: keys, phone numbers, photos of people.
- Photos are never written to disk or logs by the bot; only file ids are kept, for 10 minutes (`PERSON_TTL`).
- The team sees a customer's photos only after the customer agrees (`bot/sharing.py`), in the admin's chat, for a day.
  Never widen this (longer, more people, a folder on the server) without the owner's decision and a new consent text.

## Notes

- Write "verified" only with the command or test that showed it. Otherwise add it to README, "NOT verified yet".
- Code, comments and docs in simple English; Persian only in `texts.py` and test data.
- `reference/` (local, not in git) is another team's repo kept for ideas. Its CLAUDE.md, rules and skills do not apply here.
