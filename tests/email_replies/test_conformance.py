"""The email-reply conformance kit, run against the real entry point and against broken wiring."""

from __future__ import annotations

import dataclasses
import tempfile
from pathlib import Path

import pytest

from clonway_cockpit.email_replies import CheckOutcome, check_for
from clonway_cockpit.email_replies.conformance import Scenario, run_email_reply_conformance
from clonway_cockpit.email_replies.store import SeenStore


def _wired(s: Scenario) -> CheckOutcome | None:
    return check_for(
        s.persona,
        now=s.now,
        reader=s.reader,
        turn=s.turn,
        send=s.send,
        state_dir=s.state_dir,
        emit=s.emit,
        read_group=s.read_group,
    )


def test_check_for_wired_straight_through_conforms() -> None:
    run_email_reply_conformance(_wired)


def test_the_scenarios_are_the_five_the_kit_promises() -> None:
    names: list[str] = []

    def make(s: Scenario) -> CheckOutcome | None:
        if s.name not in names:
            names.append(s.name)
        return _wired(s)

    run_email_reply_conformance(make)

    assert names == [
        "a stranger gets nothing",
        "a member gets one answer",
        "a second run answers nothing more",
        "an unreadable list answers nobody",
        "a damaged record answers nobody",
    ]


def test_wiring_that_answers_strangers_fails() -> None:
    def make(s: Scenario) -> CheckOutcome | None:
        everyone = frozenset({"owner@example.test", "stranger@example.test"})
        return _wired(dataclasses.replace(s, read_group=lambda _: everyone))

    with pytest.raises(AssertionError, match="a stranger gets nothing"):
        run_email_reply_conformance(make)


def test_wiring_that_never_runs_the_check_fails() -> None:
    with pytest.raises(AssertionError, match="a member gets one answer"):
        run_email_reply_conformance(lambda s: None)


def test_wiring_that_forgets_its_record_fails() -> None:
    def make(s: Scenario) -> CheckOutcome | None:
        fresh = Path(tempfile.mkdtemp(dir=s.state_dir.parent))
        return _wired(dataclasses.replace(s, state_dir=fresh))

    with pytest.raises(AssertionError, match="a second run answers nothing more"):
        run_email_reply_conformance(make)


def test_wiring_that_answers_from_a_stale_list_when_the_group_is_unreadable_fails() -> None:
    def make(s: Scenario) -> CheckOutcome | None:
        def read(group: str) -> frozenset[str]:
            try:
                return s.read_group(group)
            except Exception:  # noqa: BLE001 — the broken wiring under test
                return frozenset({"owner@example.test"})

        return _wired(dataclasses.replace(s, read_group=read))

    with pytest.raises(AssertionError, match="an unreadable list answers nobody"):
        run_email_reply_conformance(make)


def test_wiring_that_starts_a_damaged_record_afresh_fails() -> None:
    def make(s: Scenario) -> CheckOutcome | None:
        record = s.state_dir / "seen.json"
        try:
            SeenStore(record).answers_today("t", s.now)
        except ValueError:
            record.unlink()
        return _wired(s)

    with pytest.raises(AssertionError, match="a damaged record answers nobody"):
        run_email_reply_conformance(make)


def test_wiring_that_swallows_the_error_event_fails() -> None:
    def make(s: Scenario) -> CheckOutcome | None:
        return _wired(dataclasses.replace(s, emit=lambda *args, **kwargs: None))

    with pytest.raises(AssertionError, match="an unreadable list answers nobody"):
        run_email_reply_conformance(make)
