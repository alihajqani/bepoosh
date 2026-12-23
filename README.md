# Bepoosh (بپوش): virtual try-on bot for Bale and Telegram

User sends a photo of themselves, then a photo of a garment. The bot returns the person wearing it.
Python 3.10+, only `requests` and `Pillow`. No local models, no GPU: every AI call goes to AvalAI.

## Flow

1. `/start`: terms (adult only, own photo only, no underwear, photos go to an AI provider, phone is kept). Nothing works before the user accepts.
   Then the user shares their phone with the contact button (Iranian mobile only). The free tries (`FREE_TRIALS`) are given once per number.
2. First photo = the person. It is remembered for 24 hours (only Bale's file id, never the picture). Next photos = garments.
3. Per try-on: one free try or `PRICE_TOMAN` from the wallet is reserved, photos are downloaded, resized, stripped of EXIF/GPS, checked by a cheap vision model
   (one adult, a wearable non-underwear item), then the image model makes the result.
   Any failure or rejection gives the money back. It is spent only after the photo is delivered.
   AvalAI's own `estimated_cost` (USD and toman) of every request is stored per job, so `/stats` shows real cost against income.
4. Pay as you go: `/wallet` shows the balance and top-up buttons (`TOPUPS`), paid with Bale Wallet (`sendInvoice`, amounts in rial = toman x 10).

## Bale and Telegram together

- One process runs both (`TELEGRAM_TOKEN` empty = Bale only). Never start a second copy on the same database: at start it refunds the running jobs of the first.
- **One wallet per phone number.** Terms and the last photo belong to an account on one messenger; money, free tries, referral, limits and blocking belong to the phone number. A top-up in Bale can be spent in Telegram at once.
- Both messengers may write the number with or without `+`; it is always stored as `98912...`.
- The number must be proven, because it opens money: the contact has to carry the sender's own `user_id` and must not be forwarded. When an account joins an existing wallet, the other accounts are told.
- Telegram takes no payments: its wallet and shop pages have a button to the Bale bot.
- Admin rights are per messenger (`ADMIN_ID`, `TELEGRAM_ADMIN_ID`). Alerts go to both. `/newshop` takes an id of the messenger it is typed in.
- An outage of one messenger does not stop the other; the admin is told after about a minute.

## Shops

- Admin: `/newshop CODE OWNER_ID NAME` (the owner gets their id with `/id`), `/shops`, `/payout CODE TOMAN` (records a transfer made by hand; Bale documents no payout API).
- Shop owner: `/shop` shows the links `https://ble.ir/<bot>?start=CODE` and `https://t.me/<bot>?start=CODE`, referred users, commission due and the plan buttons.
- Commission: `COMMISSION_PERCENT` of every wallet top-up a referred user pays, for `COMMISSION_DAYS`; spending it or admin-gifted credit earns nothing. New users only, first link wins. This is per phone number: a Bale customer who opens a shop link in Telegram is not new. An owner earns nothing from their own top-ups.
- Plan: 30 days of try-ons (`SHOP_PLANS`) that the shop's customers use for free, `SHOP_USER_LIMIT` each.
- `?start=` is documented by both messengers (docs.bale.ai/links). Fallback: the user sends `/code CODE` before sharing their phone.

## Menu and admin panel

Users work with buttons (bottom keyboard and inline). The admin also gets a panel button: numbers, shops (create, record payouts), and per user: add one try-on of money or a free try, block. Money added this way is logged in the `grants` table.

## Run

```bash
cp .env.example .env     # fill BALE_TOKEN, AVALAI_API_KEY (+ BALE_WALLET_TOKEN, ADMIN_ID)
python3 -m pip install -r requirements.txt
python3 -m pytest -q                       # no network, no keys
python3 -m bepoosh try me.jpg shirt.jpg out.png   # quality check of the AI alone, no Bale needed
python3 -m bepoosh                          # start the bot (long polling)
```

## Costs and limits (per try-on, USD from AvalAI's public catalogue, 2026-12-15)

| Model | Per image |
|---|---|
| `gemini-3.1-flash-lite-image` (default) | 0.0336 (1K) |
| `gemini-3.1-flash-image` | 0.0672 |
| `gemini-2.5-flash-image` | 0.04, but one AvalAI page says it shut down on 2026-10-02: check before use |

Measured on 2026-12-15 with the default model: AvalAI's `estimated_cost` was 0.03468 USD = 10,084 toman for a try-on (rate 290,750 toman/USD) and 0.00061 USD = 177 toman for the safety check.
Plus the vision check (a fraction of a cent). Image models need AvalAI **Tier 1**, which the docs say is reached by verifying a phone number.
AvalAI answered with `x-ratelimit-limit-requests: 5` and 100,000 tokens per minute for this account, so `AVALAI_RPM=5` makes the bot queue requests itself (about 2 try-ons per minute). Ask AvalAI or move up a tier before real traffic.
Guards against runaway cost: 1 running job per user, `DAILY_USER_ATTEMPTS` per user per day, `DAILY_FREE_LIMIT` free tries per day for everyone. A day starts at midnight in Tehran.
An image request that times out is not sent again: AvalAI may already have made and billed it.

## Alerts to the admin

- A payment that could not be recorded, has no charge id or matches no order: one alert per payment, with its charge id. The user is told to contact support. Fix it by hand from the user's page in the panel.
- `wallet does not match`: every hour each balance is compared with its top-ups, grants and charges. Money added before the `grants` table existed also shows up here, once per start.
- AvalAI refused the key or credit, a try-on cost more than 60% of its price, or AvalAI sent no cost.

## NOT verified yet (needs your keys, I could not run these)

- A real try-on from AvalAI: the request follows the docs' OpenAI-compatible format, but only a local fake server was tested. Run `python -m bepoosh try` first and look at 10 real photo pairs before selling anything.
- Bale: `sendInvoice` with a JSON `prices` array, `reply_markup` in multipart, `PreCheckoutQuery`, and the wallet's real fee. Test with `BALE_WALLET_TOKEN=WALLET-TEST-1111111111111111`. The docs state no minimum or maximum invoice amount.
- **Test before going live:** that Bale fills `contact.user_id` when the phone button is pressed. Its docs call the field optional, and without it nobody can register in Bale (the admin gets an alert that says so).
- Telegram: only tested against a local fake server. Check that the server can reach `api.telegram.org`.
- Telegram's rules say digital services sold in a bot must be paid in Telegram Stars. Whether the button to Bale is acceptable to them is not known.
- Phone numbers are given to new people after some time. The new owner of a number would open the old owner's wallet; the old accounts get a message, nothing else prevents it.
- Whether the AvalAI free credit covers image models.
- Legal side in Iran (terms, payments to a personal wallet, handling people's photos) was not researched.

## Files

`bepoosh/bot.py` handlers and job runner · `ai.py` AvalAI client · `bale.py` client for Bale and Telegram · `hub.py` what both bots share · `accounts.py` account ids · `db.py` SQLite (wallet, phones, jobs with provider cost, payments, no photos) · `texts.py` all Persian text · `images.py` clean-up
