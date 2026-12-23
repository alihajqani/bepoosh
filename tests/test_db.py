def paid(db, user, toman=100_000, charge="c1"):
    payload, rial = db.new_order(user, toman)
    return db.pay(charge, payload, user, rial, "t")


def reserve(db, user, free_cap=50, attempts=30, price=25_000):
    return db.reserve(user, free_cap, attempts, price)


def ready(db, user=1):
    db.user(user)
    db.verify_phone(user, f"98912000000{user}")


def test_free_trials_come_with_the_phone_then_no_credit(db):
    db.user(1)
    assert db.user(1)["free"] == 0  # nothing before the phone is verified
    assert db.verify_phone(1, "989120000001") == 2
    for _ in range(2):
        job, reason = reserve(db, 1)
        assert job and reason == ""
        db.finish(job, "done")
    assert reserve(db, 1) == (None, "no_credit")


def test_a_phone_gives_free_tries_only_to_its_first_account(db):
    db.user(1); db.user(2)
    assert db.verify_phone(1, "989120000001") == 2
    assert db.verify_phone(2, "989120000001") == 0  # same number on a second account
    assert db.user(2)["id"] == 1 and db.user(1)["free"] == 2  # one wallet per number
    assert db.verify_phone(1, "989120000009") == 0  # a phone is set once, a second call changes nothing
    assert db.user(1)["phone"] == "989120000001" and db.user(1)["free"] == 2


def test_failed_job_gives_free_try_back_once(db):
    ready(db)
    job, _ = reserve(db, 1)
    assert db.finish(job, "failed", "x") is True
    assert db.finish(job, "failed", "x") is False  # second call must not refund twice
    assert db.user(1)["free"] == 2


def test_wallet_is_charged_the_price_and_refunded_on_failure(db):
    ready(db)
    paid(db, 1, 60_000)
    for _ in range(2):  # use up the free tries first
        db.finish(reserve(db, 1)[0], "done")
    job, _ = reserve(db, 1)
    assert db.user(1)["balance"] == 35_000 and db.job(job)["charged"] == 25_000
    db.finish(job, "failed")
    assert db.user(1)["balance"] == 60_000
    job, _ = reserve(db, 1)
    db.finish(job, "done", "", 0.0347, 10_084)
    row = db.job(job)
    assert (row["cost_toman"], row["charged"], db.user(1)["balance"]) == (10_084, 25_000, 35_000)
    assert db.stats()["earned_toman"] == 25_000 and db.stats()["provider_cost_toman"] == 10_084


def test_balance_below_price_is_not_enough(db):
    ready(db)
    for _ in range(2):
        db.finish(reserve(db, 1)[0], "done")
    paid(db, 1, 20_000)
    assert reserve(db, 1) == (None, "no_credit") and db.user(1)["balance"] == 20_000


def test_one_running_job_per_user(db):
    ready(db)
    reserve(db, 1)
    assert reserve(db, 1) == (None, "busy")


def test_daily_attempts_cap(db):
    ready(db)
    for _ in range(3):
        job, _ = reserve(db, 1, attempts=3)
        db.finish(job, "failed")
    assert reserve(db, 1, attempts=3) == (None, "too_many")


def test_daily_free_cap_is_global_and_wallet_money_bypasses_it(db):
    ready(db, 1); ready(db, 2)
    job, _ = reserve(db, 1, free_cap=1)
    db.finish(job, "done")
    assert reserve(db, 2, free_cap=1) == (None, "free_full")
    paid(db, 2, 50_000)
    job, reason = reserve(db, 2, free_cap=1)
    assert job and db.user(2)["balance"] == 25_000 and db.user(2)["free"] == 2


def test_payment_is_idempotent_and_checked(db):
    db.user(5)
    payload, rial = db.new_order(5, 100_000)
    assert rial == 1_000_000
    assert db.pay("c1", payload, 5, rial, "t") == 100_000
    assert db.pay("c1", payload, 5, rial, "t") is None  # same update again
    assert db.user(5)["balance"] == 100_000
    assert db.pay("c2", payload, 6, rial, "t") == 0  # wrong user
    assert db.pay("c3", payload, 5, 1, "t") == 0  # wrong amount
    assert db.pay("c4", "nope", 5, rial, "t") == 0  # unknown order
    assert db.user(5)["balance"] == 100_000
    assert db.stats()["topups_toman"] == 100_000 and db.stats()["wallets_toman"] == 100_000


def test_recover_refunds_stuck_jobs(db):
    ready(db)
    reserve(db, 1)
    assert db.recover() == [1]
    assert db.user(1)["free"] == 2


def test_old_person_photo_is_forgotten(db, monkeypatch):
    db.user(1)
    db.set_person(1, "f")
    import time
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 25 * 3600)
    db.forget_old_photos()
    assert db.user(1)["person_file"] is None


def test_offset_roundtrip(db):
    assert db.offset() is None
    db.set_offset(42)
    assert db.offset() == 42
