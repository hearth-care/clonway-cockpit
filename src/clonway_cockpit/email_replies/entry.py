"""One agent's email check, from its persona's switch to the loop.

A worker calls :func:`check_for` from its own scheduled job or route, handing in how it reaches
its mailbox, how its persona answers, a folder for the record and a way to raise an error event.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from clonway_cockpit.email_replies import access_list
from clonway_cockpit.email_replies.access_list import AccessListUnavailable
from clonway_cockpit.email_replies.check import CheckOutcome, MailboxReader, Turn, run
from clonway_cockpit.email_replies.store import SeenStore
from clonway_cockpit.persona import Persona

log = logging.getLogger(__name__)

_UK = ZoneInfo("Europe/London")
_ALERT_MARKER = "access-list-alert.json"
_RECORD = "seen.json"


def _live_members(group: str) -> frozenset[str]:
    try:
        get = access_list.live_get()
    except Exception as exc:  # noqa: BLE001 — no credentials is the same as no list
        raise AccessListUnavailable(type(exc).__name__) from exc
    return access_list.members(group, get=get)


def _alert_once_a_day(
    state_dir: Path, now: datetime, exc: Exception, emit: Callable[..., None]
) -> None:
    """Raise the unreadable-list error at most once per UK day: the check may run every few
    minutes, and a list that stays unreadable would otherwise raise hundreds of alerts."""
    marker = state_dir / _ALERT_MARKER
    today = now.astimezone(_UK).date().isoformat()
    try:
        if json.loads(marker.read_text(encoding="utf-8")).get("day") == today:
            return
    except (OSError, ValueError, AttributeError):
        pass
    cause = exc.__cause__ if exc.__cause__ is not None else exc
    emit("error", "email_replies.access_list_unreadable", cause=type(cause).__name__)
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"day": today}), encoding="utf-8")
    except OSError as write_error:
        # The state folder may be a mounted bucket that refuses the write; the check must still
        # finish cleanly, at the cost of the alert repeating until the folder works again.
        log.warning("could not record the access-list alert day: %s", type(write_error).__name__)


def check_for(
    persona: Persona,
    *,
    now: datetime,
    reader: MailboxReader,
    turn: Turn,
    send: Callable[..., Any],
    state_dir: Path,
    emit: Callable[..., None],
    read_group: Callable[[str], frozenset[str]] | None = None,
) -> CheckOutcome | None:
    """Read the persona's mailbox once and answer each admitted message, in its own thread.

    Returns None, having read and written nothing, when the persona's switch is off. Only mail
    from a member of the persona's access group to the persona's own address is answered, and
    only to that member. A fault that stops the check itself (a damaged record, a mailbox that
    cannot be searched) stops it where it is, with nothing further answered, raises one
    ``email_replies.check_failed`` error event and returns ``CheckOutcome(0, 0, 0, 1)``.
    """
    switch = persona.email_replies
    if not switch.enabled:
        return None
    read = read_group if read_group is not None else _live_members
    try:
        allowed = read(switch.access_group)
    except AccessListUnavailable as exc:
        _alert_once_a_day(state_dir, now, exc, emit)
        log.info("email replies: the access list could not be read; nobody was answered")
        return CheckOutcome(0, 0, 0, 0)
    if not isinstance(allowed, frozenset) or not all(isinstance(a, str) for a in allowed):
        raise TypeError("the access list must be a frozenset of addresses")
    try:
        return run(
            now=now,
            reader=reader,
            turn=turn,
            send=send,
            store=SeenStore(state_dir / _RECORD),
            allowed=allowed,
            mailbox=persona.email.lower(),
            emit=emit,
        )
    except Exception as exc:  # noqa: BLE001 — a damaged record or a mailbox fault answers nobody
        # Nothing is retried and nothing is repaired here: a damaged record started afresh would
        # answer every message in the search window a second time, so a person looks at it.
        log.error("email replies: the check stopped: %s", type(exc).__name__)
        emit("error", "email_replies.check_failed", cause=type(exc).__name__)
        return CheckOutcome(0, 0, 0, 1)
