"""The record of which messages have been looked at, answered or refused."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from clonway_cockpit.email_replies.store import MAX_FAILURES, SeenStore

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def _store(tmp_path: Path) -> SeenStore:
    return SeenStore(tmp_path / "email_replies" / "seen.json")


def test_a_message_claimed_twice_is_run_once(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert store.claim("m1", NOW) is True
    assert store.claim("m1", NOW + timedelta(minutes=1)) is False


def test_a_claim_older_than_fifteen_minutes_with_no_answer_may_be_taken_again(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    store.claim("m1", NOW)
    assert store.claim("m1", NOW + timedelta(minutes=14, seconds=59)) is False
    assert store.claim("m1", NOW + timedelta(minutes=15, seconds=1)) is True
    # The new claim starts its own fifteen minutes.
    assert store.claim("m1", NOW + timedelta(minutes=16)) is False


def test_an_answered_message_is_never_claimed_again(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.claim("m1", NOW)
    store.answered("m1", "t1", NOW)
    assert store.claim("m1", NOW + timedelta(days=1)) is False
    assert store.is_settled("m1") is True


def test_a_refused_message_is_settled_and_keeps_its_reason(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.refused("m1", "not_authenticated", NOW)
    assert store.claim("m1", NOW + timedelta(hours=1)) is False
    assert store.is_settled("m1") is True
    saved = json.loads((tmp_path / "email_replies" / "seen.json").read_text())
    assert saved["messages"]["m1"]["reason"] == "not_authenticated"


def test_a_failed_message_can_be_claimed_again_until_three_failures(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for expected in (1, 2, 3):
        assert store.claim("m1", NOW) is True
        assert store.failed("m1", NOW) == expected
    assert MAX_FAILURES == 3
    assert store.claim("m1", NOW + timedelta(hours=2)) is False
    assert store.is_settled("m1") is True


def test_answers_are_counted_per_thread_per_uk_day(tmp_path: Path) -> None:
    store = _store(tmp_path)
    # 23:30 UTC on 14 Dec is 23:30 in London (GMT); 00:30 UTC on 15 Dec is the next UK day.
    late = datetime(2026, 12, 14, 23, 30, tzinfo=UTC)
    store.answered("m1", "t1", late)
    store.answered("m2", "t1", late)
    store.answered("m3", "t2", late)
    assert store.answers_today("t1", late) == 2
    assert store.answers_today("t2", late) == 1
    assert store.answers_today("t1", late + timedelta(hours=1)) == 0


def test_the_uk_day_follows_summer_time(tmp_path: Path) -> None:
    store = _store(tmp_path)
    # 23:30 UTC on 1 July is 00:30 BST on 2 July: a new UK day already.
    before = datetime(2026, 7, 1, 22, 30, tzinfo=UTC)
    after = datetime(2026, 7, 1, 23, 30, tzinfo=UTC)
    store.answered("m1", "t1", before)
    assert store.answers_today("t1", before) == 1
    assert store.answers_today("t1", after) == 0


def test_state_survives_a_new_store_object_on_the_same_file(tmp_path: Path) -> None:
    _store(tmp_path).answered("m1", "t1", NOW)
    again = _store(tmp_path)
    assert again.claim("m1", NOW) is False
    assert again.answers_today("t1", NOW) == 1


def test_a_missing_file_is_an_empty_record_and_a_damaged_one_is_not_silently_emptied(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    assert store.claim("m1", NOW) is True
    path = tmp_path / "email_replies" / "seen.json"
    path.write_text("{not json")
    try:
        store.claim("m2", NOW)
    except ValueError:
        pass
    else:
        raise AssertionError("a damaged record must stop the check, not restart it empty")


def test_old_records_are_dropped_when_the_file_is_next_written(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.answered("old", "t-old", NOW - timedelta(days=30))
    store.answered("new", "t-new", NOW)
    saved = json.loads((tmp_path / "email_replies" / "seen.json").read_text())
    assert "old" not in saved["messages"]
    assert "new" in saved["messages"]
    assert all("t-old" not in key for key in saved["threads"])


def test_a_sending_mark_holds_the_kind_and_is_only_reclaimable_after_the_claim_lapses(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    store.claim("m1", NOW)
    assert store.unrecorded_send("m1") is None
    store.sending("m1", "question", NOW)
    assert store.unrecorded_send("m1") == "question"
    assert store.claim("m1", NOW + timedelta(minutes=14)) is False
    assert store.claim("m1", NOW + timedelta(minutes=16)) is True
    # Taking it over does not forget that a send was started.
    assert store.unrecorded_send("m1") == "question"


def test_a_failure_after_a_sending_mark_keeps_the_mark_and_is_reclaimable_at_once(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    store.claim("m1", NOW)
    store.sending("m1", "answer", NOW)
    assert store.failed("m1", NOW) == 1
    assert store.unrecorded_send("m1") == "answer"
    assert store.claim("m1", NOW + timedelta(minutes=1)) is True


def test_answering_clears_the_sending_mark(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.claim("m1", NOW)
    store.sending("m1", "answer", NOW)
    store.answered("m1", "t1", NOW)
    assert store.unrecorded_send("m1") is None
    assert store.claim("m1", NOW + timedelta(hours=1)) is False


def test_a_started_send_stays_reclaimable_even_after_three_failures(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for _ in range(3):
        store.claim("m1", NOW)
        store.failed("m1", NOW)
    assert store.claim("m1", NOW) is False
    store.sending("m1", "apology", NOW)
    store.failed("m1", NOW)
    assert store.claim("m1", NOW) is True
