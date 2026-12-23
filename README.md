# Bepoosh (بپوش): virtual try-on bot for Bale

User sends a photo of themselves, then a photo of a garment. The bot returns the person wearing it.
Python 3.10+, only `requests` and `Pillow`. No local models, no GPU: every AI call goes to AvalAI.

## Flow

1. `/start`: terms (adult only, own photo only, no underwear, photos go to an AI provider, phone is kept). Nothing works before the user accepts.
   Then the user shares their phone with Bale's contact button (Iranian mobile only). The free tries (`FREE_TRIALS`) are given once per number.
2. First photo = the person. It is remembered for 24 hours (only Bale's file id, never the picture). Next photos = garments.
3. Per try-on: one free try or `PRICE_TOMAN` from the wallet is reserved, photos are downloaded, resized, stripped of EXIF/GPS, checked by a cheap vision model
   (one adult, a wearable non-underwear item), then the image model makes the result.
   Any failure or rejection gives the money back. It is spent only after the photo is delivered.
   AvalAI's own `estimated_cost` (USD and toman) of every request is stored per job, so `/stats` shows real cost against income.
4. Pay as you go: `/wallet` shows the balance and top-up buttons (`TOPUPS`), paid with Bale Wallet (`sendInvoice`, amounts in rial = toman x 10).

## Shops

- Admin: `/newshop CODE OWNER_ID NAME` (the owner gets their id with `/id`), `/shops`, `/payout CODE TOMAN` (records a transfer made by hand; Bale documents no payout API).
- Shop owner: `/shop` shows the link `https://ble.ir/<bot>?start=CODE`, referred users, commission due and the plan buttons.
- Commission: `COMMISSION_PERCENT` of every wallet top-up a referred user pays, for `COMMISSION_DAYS`; spending it or admin-gifted credit earns nothing. New users only, first link wins.
- Plan: 30 days of try-ons (`SHOP_PLANS`) that the shop's customers use for free, `SHOP_USER_LIMIT` each.
- NOT verified: that Bale passes the `?start=` value to the bot. Fallback: the user sends `/code CODE` before sharing their phone.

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
- Bale's phone button (`request_contact`) is documented, but the docs do not say whether `phone_number` has a `+` or country code (the bot accepts all usual forms) or whether `contact.user_id` is always filled (the bot refuses a contact only when it names another user).
- Whether the AvalAI free credit covers image models.
- Legal side in Iran (terms, payments to a personal wallet, handling people's photos) was not researched.

## Files

`bepoosh/bot.py` handlers and job runner · `ai.py` AvalAI client · `bale.py` Bale client · `db.py` SQLite (wallet, phones, jobs with provider cost, payments, no photos) · `texts.py` all Persian text · `images.py` clean-up
