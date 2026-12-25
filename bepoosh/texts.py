"""All user-facing Persian text lives here, so wording can change without touching logic."""
from __future__ import annotations

from .accounts import BALE, TELEGRAM, platform_of, raw_id
from .db.base import PERSON_TTL

PLATFORMS = {BALE: "بله", TELEGRAM: "تلگرام"}
_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa(number: int) -> str:
    """Persian digits with the Persian thousands separator."""
    return f"{number:,}".replace(",", "٬").translate(_FA)


def fa_time(text: str) -> str:
    return text.translate(_FA)


M_ME = "📷 ارسال عکس من"
M_ITEM = "👗 ارسال عکس لباس"
M_CANCEL = "❌ لغو"
M_SUPPORT = "🆘 نیاز به پشتیبانی دارم"

PHOTO_STAYS = f"{fa(PERSON_TTL // 60)} دقیقه"

WELCOME = f"""سلام! من «بپوش» هستم، پرو مجازی لباس.

عکس خودتان را بفرستید، بعد عکس لباسی که می‌خواهید امتحان کنید. چند ثانیه بعد می‌بینید آن لباس تنتان چطور می‌نشیند.

چند نکته قبل از شروع:
• فقط عکس خودتان را بفرستید و فقط افراد بالای ۱۸ سال می‌توانند استفاده کنند.
• عکس دیگران را بدون اجازه‌ی خودشان نفرستید.
• لباس زیر و عکس نامناسب پردازش نمی‌شود.
• عکس‌ها برای بررسی و ساخت تصویر به یک سرویس هوش مصنوعی ارسال می‌شوند و روی سرور ما ذخیره نمی‌شوند.
• عکس خودتان {PHOTO_STAYS} در حافظه‌ی ربات می‌ماند تا چند لباس را پشت سر هم امتحان کنید؛ بعد فراموش می‌شود.
• اگر نتیجه‌ای خوب نبود، فقط با اجازه‌ی خودتان عکس‌هایش را یک روز می‌بینیم تا ربات را بهتر کنیم.
• شماره‌ی تلفن شما نگه داشته می‌شود تا کیف پولتان در بله و تلگرام یکی باشد، از امتحان رایگان سوءاستفاده نشود و بتوانیم پشتیبانی کنیم.
• نتیجه فقط یک تصویر تقریبی است و اندازه یا جنس پارچه را نشان نمی‌دهد.

اگر موافقید، دکمه‌ی زیر را بزنید."""

ACCEPT = "قبول دارم، شروع کنیم"

PHOTO_TIP = " صاف و رو به دوربین بایستید، نور خوب باشد، چیزی جلوی بدنتان نباشد و دست‌کم از سر تا کمر دیده شوید. برای شلوار و کفش، عکس تمام‌قد بفرستید."

FIRST_STEP = f"برای شروع، دکمه‌ی «{M_ME}» را بزنید."

ACCEPTED = "ممنون! " + FIRST_STEP

ASK_PERSON = "یک عکس از خودتان بفرستید." + PHOTO_TIP

LOOKING = "عکستان رسید. چند ثانیه نگاهش می‌کنم تا مطمئن شوم برای پرو مناسب است."

ASK_ITEM = "عکس لباسی که می‌خواهید امتحان کنید را بفرستید. عکس واضح و تکی از خود لباس بهترین نتیجه را می‌دهد."

ITEM_STEP = f" حالا دکمه‌ی «{M_ITEM}» را بزنید."

STAYS = f" عکس خودتان تا {PHOTO_STAYS} می‌ماند و بعد باید دوباره آن را بفرستید."

GOT_PERSON = "عکس شما را گرفتم." + ITEM_STEP + STAYS

PERSON_GOOD = "عکستان برای پرو مناسب است." + ITEM_STEP + STAYS

PERSON_FIRST = "اول عکس خودتان لازم است و بعد عکس لباس. "
RAN_OUT = f"عکس قبلی‌تان بعد از {PHOTO_STAYS} پاک شده است. اول عکس خودتان را دوباره بفرستید و بعد عکس لباس را. "

WHICH = "این عکس خودتان است یا عکس لباس؟"
BTN_IS_ME = "عکس خودم"
BTN_IS_ITEM = "عکس لباس"
PHOTO_GONE = "این عکس را قبلاً گرفته‌ام یا زمانش گذشته است."

CANCEL_LATE = "ساخت تصویر شروع شده است و نمی‌شود لغوش کرد. چند لحظه‌ی دیگر نتیجه را می‌فرستم."


def cancelled(has_photo: bool) -> str:
    kept = (f" عکس خودتان تا {PHOTO_STAYS} می‌ماند؛ برای پاک کردن آن دکمه‌ی «{M_DELETE}» را بزنید." if has_photo
            else "")
    return "لغو شد و بابت این مرحله هزینه‌ای کم نشد. هر وقت خواستید، از دکمه‌های پایین صفحه ادامه دهید." + kept

WORKING = "در حال ساخت تصویر هستم، معمولاً کمتر از یک دقیقه طول می‌کشد. اگر ساخته نشود، هزینه‌ای کم نمی‌شود..."


def working(minutes: int) -> str:
    if minutes <= 1:
        return WORKING
    return (f"درخواست شما در صف است و تصویر حدود {fa(minutes)} دقیقه‌ی دیگر آماده می‌شود. "
            f"اگر ساخته نشود، هزینه‌ای کم نمی‌شود.")


SERVICE_DOWN = "سرویس ساخت تصویر فعلاً در دسترس نیست و مشکل از سمت ماست. هزینه‌ای از شما کم نشد. لطفاً بعداً دوباره امتحان کنید."

ERROR = "مشکلی پیش آمد و درخواست شما کامل نشد. چند لحظه بعد دوباره امتحان کنید."

BUSY = "هنوز تصویر قبلی شما آماده نشده است. چند لحظه صبر کنید."

TOO_MANY = "امروز تعداد تلاش‌های شما به سقف رسیده است. فردا دوباره امتحان کنید."

FREE_FULL = "ظرفیت امتحان رایگان امروز تمام شده است. فردا دوباره بیایید یا کیف پولتان را شارژ کنید."

REFUNDED = "هزینه‌ای از شما کم نشد."

BAD_PHOTO = "این فایل را نتوانستم به‌عنوان عکس باز کنم یا خیلی کوچک است. یک عکس دیگر بفرستید. " + REFUNDED

UNREADABLE = "عکس خودتان را نتوانستم باز کنم یا خیلی کوچک است. یک عکس دیگر از خودتان بفرستید."

FILE_GONE = "عکس قبلی شما دیگر در دسترس نیست. لطفاً دوباره عکس خودتان را بفرستید. " + REFUNDED

OWN_PROBLEMS = {
    "none": "در عکس شما فردی را به‌وضوح ندیدم. عکسی بفرستید که خودتان با نور خوب در آن دیده شوید.",
    "multiple": "در عکس شما بیش از یک نفر هست. عکسی بفرستید که فقط خودتان در آن باشید.",
    "minor": "این سرویس فقط برای افراد بالای ۱۸ سال است.",
    "explicit": "این عکس را نمی‌توانم پردازش کنم. عکس دیگری بفرستید.",
}

GARMENT_PROBLEMS = {
    "none": "در این عکس لباس یا وسیله‌ی قابل پوشیدن ندیدم. عکس واضح خود لباس را بفرستید.",
    "underwear": "برای حفظ حریم خصوصی، لباس زیر و مایو پرو نمی‌شود. لباس دیگری بفرستید.",
    "explicit": "این عکس را نمی‌توانم پردازش کنم. عکس دیگری بفرستید.",
}

# A photo that can be used but will probably not come out well. Keys: replies.ADVICE, first_look.weak_spot and "far".
WEAK_PERSON = {
    "small": "عکستان خیلی کوچک است و جزئیاتش دیده نمی‌شود. اصل عکس را بفرستید، نه نسخه‌ی کوچک‌شده‌ی آن را.",
    "dark": "عکستان خیلی تاریک است. عکسی بفرستید که در نور روز یا زیر چراغ روشن گرفته شده باشد.",
    "blurry": "عکستان تار است. گوشی را ثابت نگه دارید و یک عکس دیگر بگیرید.",
    "far": "در این عکس خیلی دور هستید. عکسی بفرستید که نزدیک‌تر باشید و بدنتان بیشتر قاب را پر کند.",
    "cut": "در این عکس بدنتان تا کمر دیده نمی‌شود. عکسی بفرستید که دست‌کم از سر تا کمر در آن باشد. "
           "اگر فقط عینک یا کلاه امتحان می‌کنید، همین عکس خوب است.",
    "turned": "در این عکس رو به دوربین نیستید. عکسی بفرستید که صاف و رو به دوربین ایستاده باشید.",
    "covered": "در این عکس دست‌ها یا وسیله‌ای جلوی بدنتان را گرفته است. عکسی بفرستید که جلوی بدنتان باز باشد.",
    "half": "برای این لباس باید پاهایتان هم در عکس باشد، ولی عکستان فقط بالاتنه را نشان می‌دهد. یک عکس تمام‌قد از خودتان بفرستید.",
    "unclear": "در این عکس خوب دیده نمی‌شوید. عکس واضح‌تری با نور خوب بفرستید.",
}

WEAK_ITEM = {
    "small": "عکس لباس خیلی کوچک است و جزئیاتش دیده نمی‌شود. عکس بزرگ‌تری از آن بفرستید.",
    "dark": "عکس لباس خیلی تاریک است. عکس روشن‌تری از آن بفرستید.",
    "blurry": "عکس لباس تار است. عکس واضح‌تری از آن بفرستید.",
    "several": "در این عکس چند لباس یا چند رنگ کنار هم است و معلوم نیست کدام را می‌خواهید. عکسی بفرستید که فقط همان یکی در آن باشد.",
    "cut": "بخشی از لباس بیرون از عکس مانده است. عکسی بفرستید که همه‌ی لباس در آن دیده شود.",
    "covered": "لباس در این عکس تا شده یا پوشیده است و شکلش معلوم نیست. عکسی بفرستید که باز باشد یا تن کسی باشد.",
    "unclear": "جزئیات لباس در این عکس دیده نمی‌شود. عکس واضح‌تری از آن بفرستید.",
}

PIECES = {"top": "بالاتنه", "bottom": "شلوار یا دامن", "whole": "کل لباس"}  # keys: ai/prompts.PIECES
WHICH_PIECE = "در این عکس چند تکه لباس هست. کدام را می‌خواهید امتحان کنید؟ تا اینجا هزینه‌ای از شما کم نشده است."

BTN_ANYWAY = "با همین عکس ادامه بده"
GO_ON = (f" اگر می‌خواهید با همین عکس بسازم، دکمه‌ی «{BTN_ANYWAY}» را بزنید. "
         "در این صورت شاید نتیجه خوب نشود، ولی هزینه‌ی امتحان کم می‌شود.")
SO_FAR = " تا اینجا هزینه‌ای از شما کم نشده است."
WARNED_RESULT = "این تصویر کاملاً شبیه شما نشد. قبل از ساخت گفته بودم که با این عکس شاید نتیجه خوب نشود."


def better_person(advice: str, again: bool = False) -> str:
    """`again`: a garment was sent already, and has to be sent once more after the new photo."""
    return WEAK_PERSON[advice] + (" بعد عکس لباس را هم دوباره بفرستید." + SO_FAR if again else "") + GO_ON


def better_item(advice: str) -> str:
    return WEAK_ITEM[advice] + SO_FAR + GO_ON


FAILED = "متأسفانه ساخت تصویر نشد. " + REFUNDED + " چند لحظه بعد دوباره امتحان کنید."

NOT_REAL_ENOUGH = ("تصویر را ساختم، اما به اندازه‌ی کافی به خود شما شبیه نبود و آن را نفرستادم. " + REFUNDED +
                   " می‌توانید دوباره امتحان کنید؛ با عکسی که صاف و رو به دوربین باشد معمولاً نتیجه بهتر می‌شود.")

RESTARTED = "ربات برای به‌روزرسانی دوباره راه‌اندازی شد و تصویر شما کامل نشد. " + REFUNDED + " لطفاً عکس لباس را دوباره بفرستید."

DISCLAIMER = f"نتیجه تقریبی است و اندازه یا جنس پارچه را نشان نمی‌دهد. برای امتحان لباس دیگر، دکمه‌ی «{M_ITEM}» را بزنید."

DELETED = "عکس ذخیره‌شده‌ی شما پاک شد. هر وقت خواستید دوباره عکس بفرستید."

BTN_GOOD_RESULT = "👍 خوب بود"
BTN_BAD_RESULT = "👎 خوب نبود"
RATED_GOOD = "ممنون! نظرتان ثبت شد."
BTN_SHARE = "اجازه می‌دهم"
BTN_NO_SHARE = "نه"


def ask_share(reward: int) -> str:
    return ("اجازه می‌دهید تیم ما عکس خودتان، عکس لباس و نتیجه را ببیند تا ربات را بهتر کنیم؟ "
            "بعد از یک روز پاکشان می‌کنیم و جایی منتشر نمی‌شوند."
            + (f" برای تشکر {fa(reward)} تومان به کیف پولتان اضافه می‌شود." if reward else ""))


def shared(toman: int, balance: int) -> str:
    return ("ممنون از کمکتان!"
            + (f" {fa(toman)} تومان به کیف پولتان اضافه شد. موجودی: {fa(balance)} تومان." if toman else "")
            + f" اگر پشیمان شدید، دکمه‌ی «{M_DELETE}» را بزنید تا عکس‌ها زودتر پاک شوند.")


SHARE_NO = "باشه، عکس‌ها را نمی‌بینیم."
SHARE_TAKEN_BACK = "باشه، اجازه‌تان را پس گرفتید و عکس‌ها را پاک می‌کنیم."
SHARE_AGAIN = "برای این عکس‌ها قبلاً اجازه داده‌اید. ممنون!"
SHARE_LATE = "عکس‌های این امتحان دیگر در دسترس نیست."
RATED_BAD_LATE = "ممنون که گفتید؛ نظرتان ثبت شد. " + SHARE_LATE
REWARD_USED = "پاداش امروز را قبلاً گرفته‌اید و این بار پاداشی اضافه نمی‌شود."
SAMPLE_PHOTOS = {"person": "عکس مشتری", "garment": "عکس لباس", "result": "نتیجه"}


def sample_caption(job_id: int, label: str) -> str:
    return f"امتحان {fa(job_id)}، {label}\nمشتری گفته نتیجه خوب نبود. این پیام تا یک روز دیگر خودکار پاک می‌شود؛ آن را ذخیره یا فوروارد نکنید."


HELP = """راهنما:
۱. دکمه‌ی «ارسال عکس من» را بزنید و عکس خودتان را بفرستید.
۲. دکمه‌ی «ارسال عکس لباس» را بزنید و عکس لباس را بفرستید.
۳. تصویر آماده را ببینید و لباس بعدی را امتحان کنید.

بقیه‌ی کارها با دکمه‌های زیر انجام می‌شود."""


ASK_PHONE = "برای فعال شدن حساب و گرفتن امتحان رایگان، شماره‌ی موبایل خودتان را بفرستید. فقط دکمه‌ی پایین را بزنید. هر شماره یک کیف پول دارد که در بله و تلگرام مشترک است."
BTN_PHONE = "ارسال شماره‌ی من"
PHONE_BAD = "شماره‌ی دریافتی معتبر نبود. فقط شماره‌ی موبایل ایرانی خودتان را با دکمه‌ی «ارسال شماره‌ی من» بفرستید."


def phone_ok(free: int) -> str:
    if free:
        return f"شماره‌ی شما ثبت شد و {fa(free)} امتحان رایگان گرفتید. " + FIRST_STEP
    return "شماره‌ی شما ثبت شد. با شارژ کیف پول می‌توانید ادامه دهید."


def tries(toman: int, price: int) -> int:
    return toman // price


def wallet_joined(free: int, balance: int, price: int) -> str:
    return (f"این شماره قبلاً ثبت شده بود و این حساب هم به همان کیف پول وصل شد.\n"
            f"موجودی: {fa(balance)} تومان ({fa(tries(balance, price))} امتحان)\n"
            f"امتحان رایگان باقی‌مانده: {fa(free)}\n\n") + FIRST_STEP


def account_joined(account: int) -> str:
    return (f"یک حساب {PLATFORMS[platform_of(account)]} با شماره‌ی شما وارد شد و از همین کیف پول استفاده می‌کند. "
            f"اگر کار خودتان نبود، دکمه‌ی «{M_SUPPORT}» را بزنید.")


BTN_TOPUP_BALE = "شارژ در ربات بله"
BTN_PLAN_BALE = "خرید اشتراک در ربات بله"


def wallet(free: int, balance: int, price: int, topup: bool = True, elsewhere: bool = False) -> str:
    text = (f"کیف پول شما\n"
            f"موجودی: {fa(balance)} تومان ({fa(tries(balance, price))} امتحان)\n"
            f"امتحان رایگان باقی‌مانده: {fa(free)}\n"
            f"هزینه‌ی هر امتحان: {fa(price)} تومان\n"
            f"اگر تصویر ساخته نشود، هزینه‌ای از شما کم نمی‌شود.")
    if topup:
        return text + f"\n\nبرای شارژ، یکی از مبلغ‌های زیر را انتخاب کنید."
    if elsewhere:
        return text + ("\n\nشارژ کیف پول فعلاً فقط در ربات بله انجام می‌شود. آنجا با همین شماره وارد شوید؛ "
                       "موجودی بلافاصله اینجا هم قابل استفاده است.")
    return text + "\n\n" + BUY_OFF


def no_credit(price: int) -> str:
    return (f"موجودی کیف پول شما برای یک امتحان کافی نیست. هر امتحان {fa(price)} تومان است. "
            f"برای ادامه، کیف پول را شارژ کنید.")


def topup_label(toman: int, price: int) -> str:
    return f"شارژ {fa(toman)} تومان ({fa(tries(toman, price))} امتحان)"


TOPUP_TITLE = "شارژ کیف پول بپوش"


def topup_description(toman: int, price: int) -> str:
    return f"شارژ {fa(toman)} تومان برای کیف پول ربات بپوش، معادل {fa(tries(toman, price))} امتحان"


def after_result(charged: int, free: int, balance: int, price: int) -> str:
    if charged:
        used = f"{fa(charged)} تومان از کیف پول کم شد. موجودی: {fa(balance)} تومان ({fa(tries(balance, price))} امتحان)"
    else:
        used = f"یک امتحان رایگان استفاده شد. امتحان رایگان باقی‌مانده: {fa(free)}"
    return DISCLAIMER + "\n\n" + used


TEST_PAYMENT = "ربات در حالت آزمایشی است و پولی از شما کم نشد."


def paid_ok(toman: int, balance: int, price: int, test: bool = False) -> str:
    start = TEST_PAYMENT if test else "پرداخت شما انجام شد و"
    return (f"{start} {fa(toman)} تومان به کیف پولتان اضافه شد. "
            f"موجودی: {fa(balance)} تومان ({fa(tries(balance, price))} امتحان).")


PAYMENT_PROBLEM = f"پرداخت شما به ما رسید اما به حسابتان اضافه نشد. دکمه‌ی «{M_SUPPORT}» را بزنید تا پیگیری کنیم."


INVOICE_UNSURE = "اینترنت قطع‌ووصل شد و مطمئن نیستم فاکتور به شما رسیده باشد. اگر آن را نمی‌بینید، دوباره دکمه‌ی شارژ را بزنید."
CHECKOUT_REFUSED = "این فاکتور معتبر نیست و پرداخت انجام نشد. لطفاً از ربات یک فاکتور تازه بگیرید."


BUY_OFF = "شارژ کیف پول اینجا هنوز فعال نیست."


CODE_HELP = "کد فروشگاه را بعد از دستور بنویسید، مثلاً:\n/code myshop"
CODE_UNKNOWN = "فروشگاهی با این کد پیدا نشد. کد را از فروشنده دوباره بپرسید."
CODE_NOT_NEW = "این کد برای حساب شما فعال نشد. کد فروشگاه فقط برای کاربران جدید و قبل از ثبت شماره‌ی تلفن است."
AFTER_SPONSORED = DISCLAIMER + "\n\nاین امتحان هدیه‌ی فروشگاه بود و هزینه‌ای از شما کم نشد."
NO_SHOP = f"فروشگاهی به نام شما ثبت نشده است. برای همکاری، دکمه‌ی «{M_SUPPORT}» را بزنید."


def arrived(name: str, gift: bool) -> str:
    extra = " امتحان‌های هدیه‌ی این فروشگاه برای شما فعال است." if gift else ""
    return f"خوش آمدید! شما از طرف فروشگاه «{name}» آمده‌اید." + extra


def shop_panel(name: str, link: str, report: dict, quota: int, days: int, percent: int,
               months_days: int, payout_min: int) -> str:
    plan = (f"اشتراک: {fa(quota)} امتحان، {fa(days)} روز مانده" if quota and days
            else "اشتراک: فعال نیست")
    return (f"فروشگاه «{name}»\n"
            f"لینک اختصاصی شما:\n{link}\n\n"
            f"مشتری‌های ثبت‌شده: {fa(report['users'])}\n"
            f"امتحان‌های هدیه‌ی انجام‌شده: {fa(report['sponsored'])}\n"
            f"پورسانت کل: {fa(report['earned'])} تومان\n"
            f"تسویه‌شده: {fa(report['paid'])} تومان\n"
            f"طلب شما: {fa(report['due'])} تومان\n\n"
            f"پورسانت: {fa(percent)} درصد از هر شارژ کیف پول مشتری تا {fa(months_days)} روز. "
            f"تسویه از {fa(payout_min)} تومان به بالا انجام می‌شود.\n"
            f"{plan}\n\n"
            f"با اشتراک ۳۰ روزه، مشتری‌هایتان لباس را رایگان امتحان می‌کنند.")


def plan_label(tries: int, toman: int) -> str:
    return f"{fa(tries)} امتحان، {fa(toman)} تومان"


PLAN_TITLE = "اشتراک فروشگاه بپوش"


def plan_description(tries: int, name: str) -> str:
    return f"{fa(tries)} امتحان هدیه برای مشتریان {name}، با اعتبار ۳۰ روز"


def plan_paid(tries: int, test: bool = False) -> str:
    return (TEST_PAYMENT + " " if test else "") + f"اشتراک فعال شد: {fa(tries)} امتحان به فروشگاه شما اضافه شد و ۳۰ روز اعتبار دارد."

M_WALLET = "👛 کیف پول"
M_DELETE = "🗑 پاک کردن عکس من"
M_HELP = "❓ راهنما"
M_SHOP = "🏪 فروشگاه من"
M_PANEL = "🛠 پنل مدیریت"
MENU_COMMANDS = {M_ME: "/me", M_ITEM: "/item", M_CANCEL: "/cancel", M_WALLET: "/wallet", M_DELETE: "/delete",
                 M_HELP: "/help", M_SUPPORT: "/support", M_SHOP: "/shop", M_PANEL: "/panel",
                 "📷 عکس جدید از خودم": "/me"}  # the last one is still on the screens of older users
MENU_READY = "دکمه‌ها پایین صفحه آماده‌اند."
BLOCKED = f"دسترسی شما به ربات بسته شده است. برای پیگیری، دکمه‌ی «{M_SUPPORT}» را بزنید."

SUPPORT_AGAIN = "درخواست شما قبلاً به پشتیبانی رسیده است. لطفاً کمی صبر کنید."
SUPPORT_FAILED = "درخواستتان به پشتیبانی نرسید. چند دقیقه بعد دوباره دکمه را بزنید."


def support_told(has_phone: bool) -> str:
    return "درخواستتان به پشتیبانی رسید. برای پیگیری " + (
        "با شماره‌ای که ثبت کرده‌اید با شما تماس می‌گیریم." if has_phone else "در همین پیام‌رسان به شما پیام می‌دهیم.")


ADMIN_TITLE = "پنل مدیریت"
A_STATS = "📊 آمار"
A_SHOPS = "🏪 فروشگاه‌ها"
A_USER = "👤 جستجوی کاربر"
A_NEWSHOP = "➕ فروشگاه جدید"
A_GIFT_FREE = "🎁 یک امتحان رایگان"
A_BLOCK = "⛔ مسدود کردن"
A_UNBLOCK = "✅ رفع مسدودی"
A_SHOW = "👤 صفحه‌ی این کاربر"
A_PAY = "ثبت تسویه"
A_CONFIRM = "بله، واریز کرده‌ام"
A_ASK_USER = "شماره‌ی موبایل کاربر یا شناسه‌ی او در همین پیام‌رسان را بفرستید."
A_ASK_SHOP = "شماره‌ی موبایل صاحب فروشگاه و نام فروشگاه را بفرستید. مثال:\n09121234567 مزون بهار\n\nکارت مخاطب فروشنده هم کافی است. اگر پیامی از کانال یا خود فروشنده فوروارد کنید، نام را از آن برمی‌دارم و بعد شماره را می‌پرسم."
A_NO_SENDER = "فرستنده‌ی این پیام مشخص نیست. پیام دیگری از خود فروشنده فوروارد کنید، یا شماره‌ی موبایل و نام فروشگاه را بنویسید. مثال:\n09121234567 مزون بهار"
A_NOT_FOUND = "کاربری پیدا نشد."
A_CODE_TAKEN = "این کد قبلاً گرفته شده است."
A_NO_SHOPS = "هنوز فروشگاهی ثبت نشده است."
A_PAYOUT_OK = "تسویه ثبت شد."
A_PAYOUT_NO = "ثبت نشد. مبلغ بیشتر از طلب فعلی است یا قبلاً ثبت شده."


def local_phone(phone: str) -> str:
    return "0" + phone[2:]


def ask_owner_phone(name: str) -> str:
    return f"شماره‌ی موبایل صاحب فروشگاه «{name}» را بفرستید. فقط کسی که با همین شماره در ربات ثبت‌نام کند صاحب فروشگاه می‌شود."


def shop_made(name: str, link: str, phone: str, registered: bool) -> str:
    owner = ("او قبلاً در ربات ثبت‌نام کرده و فروشگاه همین حالا به نامش شد." if registered else
             "هر وقت با همین شماره در ربات ثبت‌نام کند، فروشگاه به نامش می‌شود.")
    return (f"فروشگاه «{name}» ساخته شد.\nصاحب فروشگاه: {local_phone(phone)}\n{owner}\n\n"
            f"لینک معرفی (شماره در آن نیست و باز کردنش کسی را صاحب فروشگاه نمی‌کند):\n{link}")


def shop_exists(name: str, link: str) -> str:
    return f"این فروشنده قبلاً فروشگاه «{name}» را دارد:\n{link}"


def gift_money(toman: int) -> str:
    return f"💰 افزودن {fa(toman)} تومان"


def account_name(account: int) -> str:
    return f"{PLATFORMS[platform_of(account)]} {raw_id(account)}"


def user_card(user, done: int, accounts: list[int]) -> str:
    status = "مسدود" if user["blocked"] else "فعال"
    return (f"حساب‌ها: {'، '.join(map(account_name, accounts))}\nشماره: {user['phone'] or 'ثبت نشده'}\nوضعیت: {status}\n"
            f"موجودی: {fa(user['balance'])} تومان\nامتحان رایگان: {fa(user['free'])}\n"
            f"امتحان‌های انجام‌شده: {fa(done)}")


def shop_line(shop, report: dict) -> str:
    owner = local_phone(shop["owner_phone"]) if shop["owner_phone"] else account_name(shop["owner_id"])
    return (f"«{shop['name']}» ({shop['code']})\nصاحب: {owner}{'' if shop['owner_id'] else ' (هنوز ثبت‌نام نکرده)'}\n"
            f"مشتری: {fa(report['users'])}، سهمیه: {fa(shop['quota'])}\n"
            f"طلب: {fa(report['due'])} تومان، تسویه‌شده: {fa(report['paid'])} تومان")


def confirm_payout(code: str, due: int) -> str:
    return f"{fa(due)} تومان را برای فروشگاه {code} واریز کرده‌اید؟"


STAT_NAMES = {
    "users": "کاربران", "bale_accounts": "حساب بله", "telegram_accounts": "حساب تلگرام", "with_phone": "با شماره", "buyers": "خریداران", "done": "کل امتحان‌ها",
    "done_today": "امتحان امروز", "rejected_today": "رد شده‌ی امروز", "failed_today": "ناموفق امروز",
    "looks_refused_today": "رد در بررسی اولیه‌ی امروز", "liked": "👍 خوب بود", "disliked": "👎 خوب نبود",
    "topups_toman": "کل شارژها (تومان)", "plans_toman": "کل اشتراک‌ها (تومان)",
    "commission_due_toman": "پورسانت بدهکار (تومان)", "wallets_toman": "موجودی کیف پول‌ها (تومان)",
    "earned_toman": "مصرف کاربران (تومان)", "provider_cost_toman": "هزینه‌ی AvalAI (تومان)",
}


def stats(values: dict) -> str:
    return "\n".join(f"{STAT_NAMES.get(k, k)}: {fa(v)}" for k, v in values.items())


def shop_yours(name: str) -> str:
    return f"فروشگاه «{name}» به نام شما ثبت شده است. لینک اختصاصی و پورسانتتان را با دکمه‌ی «{M_SHOP}» ببینید."


JOB_STATUS = {"running": "در حال ساخت", "done": "فرستاده شد", "failed": "ناموفق", "rejected": "عکس رد شد"}


def support_request(account: int, name: str, username: str, card: str, job, payment, when) -> str:
    """What the admin gets when a customer asks for help. `when` turns a time into text."""
    lines = [f"🆘 {account_name(account)} پشتیبانی می‌خواهد.",
             "نام: " + (name or "نامشخص") + (f" (@{username})" if username else ""), card]
    if job:
        lines.append(f"آخرین امتحان: {JOB_STATUS.get(job['status'], job['status'])}، {when(job['created_at'])}"
                     + (f"\nدلیل: {job['reason']}" if job["reason"] else ""))
    if payment:
        lines.append(f"آخرین پرداخت: {fa(payment['toman'])} تومان، {when(payment['created_at'])}")
    return "\n".join(lines)
