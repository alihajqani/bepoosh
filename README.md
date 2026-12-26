# Bepoosh (بپوش): virtual try-on bot for Bale and Telegram

User sends a photo of themselves, then a photo of a garment. The bot returns the person wearing it.
Python 3.10+, only `requests` and `Pillow`. No local models, no GPU: every AI call goes to AvalAI.

## Flow

1. `/start`: terms (adult only, own photo only, no underwear, photos go to an AI provider, phone is kept). Nothing works before the user accepts.
   Then the user shares their phone with the contact button (Iranian mobile only). The free tries (`FREE_TRIALS`) are given once per number.
2. Two buttons open the two steps (`bot/steps.py`): "send my photo" and "send the garment photo". Every step has a cancel button. A photo sent without a button is not refused: the bot asks whether it is the person or a garment. A step stays open when the bot asks for another photo (refused, weak, unreadable, no money yet).
   The photo of the person is remembered for 10 minutes (`PERSON_TTL`; only the messenger's file id, never the picture) and looked at the moment it arrives (see "The first look").
3. Per try-on: one free try or `PRICE_TOMAN` from the wallet is reserved, photos are downloaded, resized, stripped of EXIF/GPS, the garment gets its first look, then the image model makes the result.
   Any failure or rejection gives the money back. It is spent only after the photo is delivered.
   AvalAI's own `estimated_cost` (USD and toman) of every request is stored per job, so `/stats` shows real cost against income.
4. Pay as you go: `/wallet` shows the balance and top-up buttons (`TOPUPS`), paid with Bale Wallet (`sendInvoice`, amounts in rial = toman x 10).

## The first look at a photo

Before the expensive picture, each photo is looked at (`ai/first_look.py`, `bot/first_look.py`):

1. Free, on this computer: tiny, dark or blurred. The limits are far below what our good photos measure, because a false alarm costs a customer more than a bad photo that slips through.
2. One question to the vision model per photo. **Refused**: nobody or several people, maybe a minor, nudity, not a wearable item, underwear. **Advice**: the person is cut off, turned away, covered or far away; the item is one of several, cut off, folded or unclear.

- Advice says what is wrong and how to fix it, with a button to go on with the same photo. The button skips the advice only, never a refusal. A try-on stopped by advice gives the money back.
- An item for the legs or feet (trousers, a dress, shoes) on a photo that ends at the waist or hips: we advise a full-length photo before making anything.
- An outfit of several pieces: the bot asks which one, with buttons for the top, the trousers or skirt, or all of it (`PIECES` in `ai/prompts.py`). Only that piece is shown to the model, asked for and checked. Answering accepts nothing: a poor picture is still refunded.
- Both were asked about 9 people and 8 garments on 2026-12-25 for 2,681 toman: all right, with one long parka called an item for the legs.
- **Whoever goes on after the warning pays for the picture, good or not** (the owner's rule). The warning says so before the button is pressed. Only a broken frame, new bare skin or a failure on our side still gives the money back, because then no picture is sent.
- The person is looked at once, on arrival, and the answer is kept with the photo. At most 10 a day per account; after that, or when the look fails, the customer goes on and the job looks.
- After 10 minutes the garment button asks for the person first.
- The cost of looks on arrival is in `provider_cost_toman` of `/stats`, not in the cost of a job.

## A server that cannot reach Telegram

`api.telegram.org` does not answer from servers in Iran, but Cloudflare does. `deploy/telegram-gateway.js` is a Cloudflare Worker that passes on only the calls this bot makes, only with a secret, and never caches a photo. Bale and AvalAI are reached directly.

1. Cloudflare > Workers > create a Worker, paste the file, deploy. Keep Workers Logs off: the address of a request contains the bot's token.
2. Its settings: a **Secret** `GATEWAY_SECRET` (`openssl rand -hex 24`) and a custom domain, because `workers.dev` may be blocked.
3. In `.env`: `TELEGRAM_API_BASE=https://that-domain` and `TELEGRAM_GATEWAY_SECRET`. `deploy/bepoosh.service` is the systemd unit.

Photos need one step more. Measured on our server on 2026-12-24: its connections to Cloudflare stop after about 100 KB down or 30 KB up, on every address and port tried, while connections from Cloudflare to the server carry 1.3 MB. So the Worker comes for the photos (`messenger/relay.py`):

4. A DNS record in the same domain that points to the server (proxied), and `deploy/relay.nginx` with a certificate for it.
5. In `.env`: `TELEGRAM_RELAY_URL=https://that-name`. Photos stay in memory, need the secret and a one-time address.

## Several AvalAI keys

`AVALAI_API_KEY=key1,key2`. The keys take turns, each with its own `AVALAI_RPM`. Before a picture the bot asks AvalAI for the credit of the key (`GET /user/v1/credit`, free) and passes over one with less than `AVALAI_MIN_CREDIT`. If AvalAI refuses a key anyway, it rests for 10 minutes and the next one is asked; the admin is told once. Personal keys only (`aa-...`): a project key cannot see its balance and is used until it is refused.

Gifts are not in AvalAI's `remaining_irt`, only in `total_unit`; a package counts only for the models it names.

## Bad results

- Under every result: "the result was not good". The bot then asks whether the team may see the three photos, to improve the bot. Nothing is shown before the customer agrees.
- They go to the first admin's chat (Bale if `ADMIN_ID` is set) and the bot deletes them within a day. No photo is kept on the server, only file ids: 10 minutes without the permission (after that the button answers that it is too late), a day with it. "No" or "delete my photo" takes them back at once.
- Reward: `SHARE_REWARD` toman, only for a try-on paid from the wallet, once a day per phone number. It is a row in `grants` with its `job`. When it is not due, the question does not promise it.
- If the bot is down for more than a day, or a photo cannot be deleted, the admin is asked to delete it by hand: both messengers refuse to delete a message older than 48 hours.

## Bale and Telegram together

- One process runs both (`TELEGRAM_TOKEN` empty = Bale only). Never start a second copy on the same database: at start it refunds the running jobs of the first.
- **One wallet per phone number.** Terms and the last photo belong to an account on one messenger; money, free tries, referral, limits and blocking belong to the phone number. A top-up in Bale can be spent in Telegram at once.
- Both messengers may write the number with or without `+`; it is always stored as `98912...`.
- The number must be proven, because it opens money: the contact has to carry the sender's own `user_id` and must not be forwarded. When an account joins an existing wallet, the other accounts are told.
- Telegram takes no payments: its wallet and shop pages have a button to the Bale bot.
- Admin rights are per messenger (`ADMIN_ID`, `TELEGRAM_ADMIN_ID`). Alerts go to both. `/newshop` takes an id of the messenger it is typed in.
- An outage of one messenger does not stop the other; the admin is told after about a minute.

## Shops

- Admin: `/newshop [CODE] PHONE NAME`, `/shops`, `/payout CODE TOMAN` (records a transfer made by hand; Bale documents no payout API). The panel also takes a contact card, or a forwarded post for the name and then asks for the number.
- A shop is made for a phone number and belongs to whoever proves it with the contact button, now or later. Opening the link makes nobody the owner, and the number is not in the link. One shop per number. A wrong number cannot be changed in the bot: check it in the answer.
- Shop owner: `/shop` shows the links `https://ble.ir/<bot>?start=CODE` and `https://t.me/<bot>?start=CODE`, referred users, commission due and the plan buttons.
- Commission: `COMMISSION_PERCENT` of every wallet top-up a referred user pays, for `COMMISSION_DAYS`; spending it or admin-gifted credit earns nothing. New users only, first link wins. This is per phone number: a Bale customer who opens a shop link in Telegram is not new. An owner earns nothing from their own top-ups.
- Plan: 30 days of try-ons (`SHOP_PLANS`) that the shop's customers use for free, `SHOP_USER_LIMIT` each.
- `?start=` is documented by both messengers (docs.bale.ai/links). Fallback: the user sends `/code CODE` before sharing their phone.

## Menu and admin panel

Users work with buttons (bottom keyboard and inline). The admin also gets a panel button: numbers, shops (create, record payouts), and per user: add one try-on of money or a free try, block. Money added this way is logged in the `grants` table.

For learning from real users: `looks` keeps what the first look said about each photo of a person (`ok`, the reason it was refused, or `error`), and `jobs.liked` keeps the 👍 / 👎 under a picture (the last tap counts, no money moves). Neither holds a photo. The panel shows the totals; reasons: `SELECT result, COUNT(*) FROM looks GROUP BY result`.

The support button is always in the menu, next to the phone button, and under messages about a failed try-on, an unrecorded payment or a block. A tap sends the admin on both messengers the customer's name, phone, balance, last try-on and last payment, with a button to their page; the admin then calls or writes to them. One request per 10 minutes (a day for someone who is blocked).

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

Measured on 2026-12-15 with the default model: AvalAI's `estimated_cost` was 0.03468 USD = 10,084 toman for a try-on (rate 290,750 toman/USD) and 0.00061 USD = 177 toman for the safety check, which was then one question about both photos.
Image models need AvalAI **Tier 1**, which the docs say is reached by verifying a phone number.
AvalAI answered with `x-ratelimit-limit-requests: 5` and 100,000 tokens per minute for this account, so `AVALAI_RPM=5` makes the bot queue the image requests itself (5 pictures per minute). The catalogue gives the vision model its own limit (150), so its checks do not wait. Ask AvalAI or move up a tier before real traffic.
Guards against runaway cost: 1 running job per user, `DAILY_USER_ATTEMPTS` per user per day, `DAILY_FREE_LIMIT` free tries per day for everyone. A day starts at midnight in Tehran.
An image request that times out is not sent again: AvalAI may already have made and billed it.

## Is it still the same person?

The model sometimes makes the body wider, moves the hands or crops the photo, whatever the prompt says. The main cause was size: a shop photo fills its frame, and the model enlarged the body to meet it. So (`ai/framing.py`):

- The model gets only the part of the photo around the person, enlarged; the finished part is put back into the photo behind a soft edge.
- The item is cut out of its photo (the first look says where it is) and put on a large white frame, as wide in it as the body is in the person's photo. The frame is 2560 high because a small item came back with a blurred fabric and the collar of the old jacket. It has another shape than the person's photo: with the same shape, the model laid the item's photo over the customer in 2 of 8 pairs.
- When someone else wears the item, their face is covered before the photo goes to the image model and to the check, and the model is told to take only the item. Before that, their face, hands and skin colour came along.
- The finished photo is enlarged to the detail of the new picture, up to 2560.

Good bodies on 2026-12-24, one person and one shirt: 1 of 4 with neither, 1 of 3 with only the first, 3 of 3 with only the second but brighter colours, 3 of 3 with both and the right colours.
The whole path on two photos of one person with a short-sleeved shirt, a T-shirt and a coat: 6 good bodies of 6, about 10,500 toman each. Two small faults got past the check: held sunglasses lost their lenses, and a closed coat came out open.

Still, each picture is checked before it is sent:

1. Free, on this computer (`ai/quality.py`): the frame shape (the one asked for, or the customer's photo's own, which the model sometimes keeps), whether the changed area is more than 1.1 x as wide as the body in the customer's photo, and whether the lower end of the body (thighs or feet, wherever the photo ends) still is a body and not the scenery beside it. The last one is from 2026-12-25, when a paid picture came without legs: that one measured 85%, 78 pairs of good pictures at most 36%, the limit is 60%. It cannot decide when the item has the colour of the scenery (a green dress on grass) or when the body fills the photo; other lost parts, such as a hand, are not measured. Those are left to step 2.
2. The vision model (about 280 toman): lost or extra parts of the body, pose, held objects, face, framing, new bare skin, and whether the item looks like its shop photo. It did not notice a wider body in tests, which is why step 1 exists.

A picture with any fault is made once more, and the image model is told what was wrong with the first (`CORRECTIONS` in `ai/prompts.py`). If a picture without a serious fault (body, lost parts, face, framing, new bare skin) exists after that, the one with fewer faults is sent and charged, small faults (pose, held objects, look of the item) or not. Otherwise nothing is sent (except to a customer who was warned, see "The first look"), the money goes back, and AvalAI's bill for both (about 20,000 toman) is ours. The log says why each one was refused.

The 1.1 limit was chosen after seeing 11 pictures of two people in one shirt: good ones reached 1.07 x, bad ones started at 1.13 x. The gap is small, so watch the log.
The vision step, on 6 pictures: it caught a shirt opened over a bare chest, let a wrongly opened coat pass, and refused one good picture for its pose.

The same photo and shirt with `CUT_BODY`, made twice on 2026-12-25 (about 10,100 toman each): the body was whole both times. Left over: a watch nobody wore, a closed shirt worn open, and in the second one brown trousers and swapped hands.

The vision step with the questions of 2026-12-25 (about 355 toman): it found the lost legs and the moved hand in that day's bad picture, the watch in both new ones, and the trousers and hands in the second; 4 of 4 good pictures passed. It wrote that the shirt was open and the shop's closed, yet judged "same", so the code compares those two answers itself.
Eight harder pairs from Wikimedia Commons on 2026-12-25 (`results/challenge-2026-12-25/`, not in git): with the code of commit b6298bf, 4 could be sent, 2 were rightly refused twice, and 2 were refused once before the budget ended. After the changes to the item's frame and the covered face, the four that had failed were made again: 3 could be sent. The four that were good before were not made again.

Known weak spots: a shirt that was tucked in is sometimes shown hanging out, and clothes much wider than the body would be cut at the edge of the view. An open jacket can bring along the shirt that the other person wore under it. A whole outfit on a photo that ends at the hips fails, so we now advise against it first: the body shrinks to show it all (refused, money back).

## Alerts to the admin

- A payment that could not be recorded, has no charge id or matches no order: one alert per payment, with its charge id. The user gets the support button. Fix it by hand from the user's page in the panel.
- `wallet does not match`: every hour each balance is compared with its top-ups, grants and charges. Money added before the `grants` table existed also shows up here, once per start.
- AvalAI refused the key or credit, a try-on cost more than 60% of its price, or AvalAI sent no cost.

## NOT verified yet (needs your keys, I could not run these)

- The last wording of `TRY_ON_PROMPT` point 4 and of `CORRECTIONS` (2026-12-25), written after the two pictures below: do the invented watch and the opened shirt stay away? How often legs are still lost: ten pairs are too few to say. AvalAI wants more on a key than a picture costs: it refused one with 0.09 USD (about 26,000 toman), so `AVALAI_MIN_CREDIT=15000` is probably too low.
- Pictures of one chosen piece of an outfit: only the questions were tested with real photos. Skin colour (`tone`) and `bare2` in the check: tested in code only, no such fault came up in the last pictures.
- The first look, asked about 41 photos on 2026-12-25 for 4,786 toman (117 each): no false advice on 8 single people and 15 garments; right about 3 cut off people, a cut off garment, three garments side by side, two people, and garments sent as a person. One miss: a sheet with four pictures of one man counted as one person. Not tried: people seen from behind, crossed arms, folded clothes, and anyone but one man and one woman.
- The two photo buttons and cancel, in the real messengers. An open step lives in memory: after a restart the next photo is asked about.
- Other people, sitting or side-on poses, trousers, skirts, shoes and bags. Very wide clothes (an abaya) may be refused by mistake: look for `not good enough` in the log.
- The box around the customer that the vision model reports: right on two photos of one standing man. A wrong box means a wrong view (see `body at` in the log).
- That AvalAI accepts `generationConfig.imageConfig.aspectRatio` for this model (if it answers 400, the bot sends the request without it).
- A payment with the real wallet token on the current code. Bale: `reply_markup` in multipart and the wallet's real fee. An invoice, its checkout and the top-up worked live with the test token on 2026-12-24. Bale refuses test invoices to anyone but the bot's owner (403); `TEST_TOPUP=1` gives everyone free top-ups instead. The docs state no minimum or maximum invoice amount.
- Bad results: sending a photo to the admin and deleting it at once worked live in Bale on 2026-12-24. Deleting after 23 hours, and in Telegram, is from the docs only.
- Worked live on the server on 2026-12-24: one whole try-on in Telegram through the gateway and the relay, with four AvalAI keys taking turns. A key without credit was passed over live on 2026-12-26 (server log). Not seen live: a customer who shares a bad result.
- A picture in the shape of the customer's own photo (777x1280 gave 800x1318 on 2026-12-26, and was refused then): now accepted and compared, tested with drawn images only. The pictures of that try-on are not kept, so whether they were good is not known.
- Telegram's rules say digital services sold in a bot must be paid in Telegram Stars. Whether the button to Bale is acceptable to them is not known.
- Phone numbers are given to new people after some time. The new owner of a number would open the old owner's wallet; the old accounts get a message, nothing else prevents it.
- Whether the AvalAI free credit covers image models.
- Legal side in Iran (terms, payments to a personal wallet, handling people's photos) was not researched.

## Before going live

Put the real wallet token back, set `TEST_TOPUP=0`, and do not carry the test database over: its trial top-ups look like money and count as shop commission.

## Logo and banners

`brand/` has the logo and the banner that shops post with their link. `python3 brand/banner.py "NAME" --logo FILE` puts a shop's name and logo on the label; it needs Google Chrome and the fonts Lalezar and Vazirmatn, and is not used by the bot.

## Files

```
bepoosh/
  __main__.py      starts the bots, or tries the AI on two files
  config.py        settings from .env
  accounts.py      one number per account: Bale plain, Telegram negative
  texts.py         all Persian text
  bot/             what the bot does
    bot.py           which part answers which message or button
    base.py          what every part uses: settings, sending, alerts
    polling.py       receiving updates, retries, hourly housekeeping
    signup.py        terms and phone number
    menu.py          buttons
    steps.py         the two photo buttons, cancel, and a photo that came without a button
    first_look.py    the customer's photo on arrival, going on against our advice
    tryon.py         the job, from a garment photo to the picture or the refund
    sharing.py       a bad result: permission, reward, showing the admin, deleting after a day
    support.py       the button that calls the admin
    payments.py      wallet page, invoices, money that arrives
    shops.py         shop links and the shop owner's page
    admin.py         the admin's panel and commands
  ai/              making the picture
    fitting.py       one try-on: check, make, compare, once more
    first_look.py    is a photo good enough: free checks, then one cheap question
    provider.py      AvalAI client
    keys.py          which AvalAI key is next, and its credit
    prompts.py       what the models are asked
    replies.py       reading their answers
    photos.py        cleaning the customer's files
    framing.py       the view around the person, the item at the right size, putting the result back
    quality.py       faults found without AI, and which ones are serious
  db/              SQLite (no photos)
    schema.py        tables
    base.py          connection, transactions
    wallets.py, jobs.py, payments.py, shops.py, samples.py, reports.py
  messenger/       client.py for Bale and Telegram, hub.py for what both bots share, relay.py: photos through the gateway
tests/             helpers.py: pretend messenger and AI
deploy/            systemd units, daily database backup, the Cloudflare Worker for Telegram, nginx for its photos
```
