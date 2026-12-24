"""Several AvalAI keys: ask what is left on one, use the next when it is empty, and tell the admin."""
import json
from dataclasses import replace

import pytest

from bepoosh.ai.provider import Provider
from bepoosh.ai.replies import ProviderError
from bepoosh.config import load
from helpers import CREDIT, SCRIPT, SEEN, credit, image_reply, jpeg

EMPTY = (429, {"error": {"code": "insufficient_quota", "message": "Your remaining balance of 0.001 UNIT(s) ..."}})
VERDICT = {"choices": [{"message": {"content": '{"person":"ok","garment":"ok"}'}}]}


@pytest.fixture
def make(server, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)

    def build(keys="A,B", **kw):
        ai = Provider(keys, server, "m", "v", **kw)
        ai.told = []
        ai.keys.report = lambda key, text: ai.told.append(text)
        return ai
    return build


def used():
    return [headers["Authorization"].removeprefix("Bearer ") for _, headers, _ in SEEN]


def picture(ai, times=1):
    for _ in range(times):
        SCRIPT.append((200, image_reply()))
        ai.try_on(jpeg(), jpeg())


def test_keys_take_turns(make):
    CREDIT.update(A=credit(100_000), B=credit(100_000))
    picture(make(), 4)
    assert used() == ["A", "B", "A", "B"]


def test_a_key_without_credit_is_never_asked_for_a_picture(make):
    CREDIT.update(A=credit(9_000), B=credit(100_000))
    ai = make()
    picture(ai, 3)
    assert used() == ["B", "B", "B"]
    assert ai.told == ["AvalAI key 1 of 2 has no credit left for a picture (9000 toman)"]  # once, not every time


def test_a_refilled_key_is_used_again(make):
    CREDIT.update(A=credit(0), B=credit(100_000))
    ai = make()
    picture(ai)
    CREDIT["A"] = credit(100_000)
    picture(ai, 2)
    assert sorted(used()) == ["A", "B", "B"]


def test_gift_credit_counts_and_a_package_only_for_its_own_model(make):
    CREDIT.update(A=credit(0, gpt=300_000), B=credit(0, m=300_000))
    picture(make(), 2)
    assert used() == ["B", "B"]


def test_nothing_is_sent_when_every_key_is_empty(make):
    CREDIT.update(A=credit(0), B=credit(100))
    with pytest.raises(ProviderError) as e:
        make().try_on(jpeg(), jpeg())
    assert e.value.kind == "account" and not SEEN


def test_little_credit_is_still_enough_for_the_cheap_checks(make):
    CREDIT["A"] = credit(5_000)
    SCRIPT.append((200, VERDICT))
    assert make("A").check(jpeg(), jpeg()).ok


def test_an_unknown_balance_does_not_stop_the_work(make):
    picture(make("A"))  # the server refuses to say
    CREDIT["A"] = {"surprise": 1}
    picture(make("A"))
    assert used() == ["A", "A"]


def test_out_of_credit_answer_moves_to_the_next_key(make):
    """AvalAI says it with 429, the code of "too many requests", so waiting and asking again would not help."""
    CREDIT.update(A=credit(100_000), B=credit(100_000))
    ai = make()
    SCRIPT.append(EMPTY)
    picture(ai, 2)
    assert used() == ["A", "B", "B"]  # A is left alone for a while
    assert len(ai.told) == 1 and "key 1 of 2" in ai.told[0]


def test_out_of_credit_answer_with_one_key_is_an_account_problem(make):
    SCRIPT.append(EMPTY)
    with pytest.raises(ProviderError) as e:
        make("A").try_on(jpeg(), jpeg())
    assert e.value.kind == "account" and used() == ["A"]


def test_a_refused_key_does_not_stop_the_others(make):
    ai = make()
    SCRIPT.append((401, {"error": "invalid key"}))
    picture(ai)
    assert used() == ["A", "B"] and len(ai.told) == 1


def test_a_single_refused_key_is_tried_again_next_time(make):
    ai = make("A")
    SCRIPT.append((403, {}))
    with pytest.raises(ProviderError):
        ai.try_on(jpeg(), jpeg())
    picture(ai)
    assert used() == ["A", "A"]


def test_a_lost_answer_is_not_paid_for_again_with_another_key(make, monkeypatch):
    import requests
    ai, sent = make(), []

    def lost(*a, **kw):
        sent.append(1)
        raise requests.ReadTimeout()
    monkeypatch.setattr(ai._http, "post", lost)
    with pytest.raises(ProviderError):
        ai.try_on(jpeg(), jpeg())
    assert len(sent) == 1


def test_each_key_has_its_own_limit_per_minute(make, monkeypatch):
    now, slept = [1000.0], []
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    monkeypatch.setattr("time.sleep", lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    ai = make(rpm=1)
    picture(ai, 2)
    assert not slept
    picture(ai)
    assert len(slept) == 1 and used() == ["A", "B", "A"]


def test_no_key_is_ever_written_to_the_log_or_an_alert(make, caplog):
    ai = make("SECRET1,SECRET2")
    SCRIPT.extend([(401, {}), (401, {})])
    with pytest.raises(ProviderError) as e:
        ai.try_on(jpeg(), jpeg())
    assert "SECRET" not in caplog.text + str(e.value) + "".join(ai.told)


def test_keys_come_from_one_setting(monkeypatch, tmp_path, env):
    monkeypatch.setenv("AVALAI_API_KEY", " A , B,A,, ")
    cfg = load(str(tmp_path / "none"))
    assert cfg.avalai_keys == ("A", "B")
    bot, _, _, db = env
    bot.cfg = replace(cfg, avalai_rpm=5)
    monkeypatch.setattr(db, "running", lambda: 10)
    assert bot.wait_minutes() == 2  # 20 pictures, 10 a minute
