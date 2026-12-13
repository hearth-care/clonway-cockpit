"""Which messages the check has looked at, and how many answers each thread has had today.

One small JSON file under the state root. It holds message ids, thread ids, states and
counts only; no address, subject or body is ever written here.
"""

from __future__ import annotations

import fcntl
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

from clonway_cockpit.obs.atomicio import atomic_write_bytes

CLAIM_LIFETIME: Final = timedelta(minutes=15)
MAX_FAILURES: Final = 3
_MESSAGE_RETENTION: Final = timedelta(days=14)
_UK: Final = ZoneInfo("Europe/London")
_THREAD_LOCK: Final = threading.Lock()


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """One writer at a time across threads and processes, on a lock file of its own."""
    with _THREAD_LOCK, path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _uk_day(now: datetime) -> str:
    return now.astimezone(_UK).date().isoformat()


def _stamp(now: datetime) -> str:
    return now.astimezone(UTC).isoformat(timespec="seconds")


def _carried(entry: dict[str, Any] | None) -> dict[str, Any]:
    """What a message's record keeps from one attempt to the next."""
    entry = entry or {}
    kept: dict[str, Any] = {"failures": entry.get("failures", 0)}
    for field in ("sending", "unreadable"):
        if entry.get(field):
            kept[field] = entry[field]
    return kept


class SeenStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = path.with_name(f".{path.name}.lock")

    def _load(self) -> dict[str, Any]:
        if not self._path.exists():
            return {"messages": {}, "threads": {}}
        data = json.loads(self._path.read_text(encoding="utf-8"))
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("messages"), dict)
            or not isinstance(data.get("threads"), dict)
        ):
            # Starting again from nothing would answer every message in the search window a
            # second time, so a damaged record stops the check instead.
            raise ValueError("the email-replies record is damaged")
        return data

    def _save(self, data: dict[str, Any], now: datetime) -> None:
        cutoff = _stamp(now - _MESSAGE_RETENTION)
        data["messages"] = {k: v for k, v in data["messages"].items() if v.get("at", "") >= cutoff}
        keep_days = {_uk_day(now - timedelta(days=d)) for d in range(3)}
        data["threads"] = {
            k: n for k, n in data["threads"].items() if k.split("|", 1)[0] in keep_days
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(self._path, json.dumps(data, indent=2, sort_keys=True).encode("utf-8"))

    def _update(self, now: datetime, change: Any) -> Any:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with _locked(self._lock):
            data = self._load()
            result = change(data)
            self._save(data, now)
            return result

    def is_settled(self, message_id: str) -> bool:
        """True when nothing more will ever be done with this message."""
        entry = self._load()["messages"].get(message_id)
        if entry is None:
            return False
        if entry["state"] in {"answered", "refused", "given_up"}:
            return True
        # A started send is settled from the agent's thread, however many tries failed before it.
        return entry.get("failures", 0) >= MAX_FAILURES and not entry.get("sending")

    def claim(self, message_id: str, now: datetime) -> bool:
        def change(data: dict[str, Any]) -> bool:
            entry = data["messages"].get(message_id)
            if entry is not None:
                if entry["state"] in {"answered", "refused", "given_up"}:
                    return False
                if entry.get("failures", 0) >= MAX_FAILURES and not entry.get("sending"):
                    return False
                if (
                    entry["state"] in {"claimed", "sending"}
                    and now - datetime.fromisoformat(entry["at"]) <= CLAIM_LIFETIME
                ):
                    return False
            data["messages"][message_id] = {
                "state": "claimed",
                "at": _stamp(now),
                **_carried(entry),
            }
            return True

        return bool(self._update(now, change))

    def sending(self, message_id: str, kind: str, now: datetime) -> None:
        """Written just before a send. From here the message is never given to the model again:
        whoever finds the mark later settles it from the agent's own thread, not by sending afresh."""

        def change(data: dict[str, Any]) -> None:
            entry = data["messages"].get(message_id, {})
            data["messages"][message_id] = {
                "state": "sending",
                "at": _stamp(now),
                **_carried(entry),
                "sending": kind,
            }

        self._update(now, change)

    def unrecorded_send(self, message_id: str) -> str | None:
        """The kind of answer (answer, question, apology) whose send was started but never
        recorded as finished, or None."""
        entry = self._load()["messages"].get(message_id)
        if entry is None or entry["state"] in {"answered", "refused", "given_up"}:
            return None
        kind = entry.get("sending")
        return str(kind) if kind else None

    def answered(self, message_id: str, thread_id: str, now: datetime) -> None:
        def change(data: dict[str, Any]) -> None:
            data["messages"][message_id] = {
                "state": "answered",
                "at": _stamp(now),
                "thread": thread_id,
            }
            key = f"{_uk_day(now)}|{thread_id}"
            data["threads"][key] = data["threads"].get(key, 0) + 1

        self._update(now, change)

    def refused(self, message_id: str, reason: str, now: datetime) -> None:
        def change(data: dict[str, Any]) -> None:
            data["messages"][message_id] = {"state": "refused", "at": _stamp(now), "reason": reason}

        self._update(now, change)

    def failed(self, message_id: str, now: datetime) -> int:
        """Release the claim after a failed attempt; returns the attempts that have now failed."""

        def change(data: dict[str, Any]) -> int:
            entry = data["messages"].get(message_id, {})
            carried = _carried(entry)
            carried["failures"] = carried["failures"] + 1
            data["messages"][message_id] = {"state": "failed", "at": _stamp(now), **carried}
            return int(carried["failures"])

        return int(self._update(now, change))

    def thread_unreadable(self, message_id: str, now: datetime) -> int:
        """A started send could not be checked against the thread; returns how many times."""

        def change(data: dict[str, Any]) -> int:
            entry = data["messages"].get(message_id, {})
            carried = _carried(entry)
            carried["unreadable"] = carried.get("unreadable", 0) + 1
            data["messages"][message_id] = {"state": "failed", "at": _stamp(now), **carried}
            return int(carried["unreadable"])

        return int(self._update(now, change))

    def gave_up(self, message_id: str, now: datetime) -> None:
        """Nothing more will be done with this message; no answer is claimed for it."""

        def change(data: dict[str, Any]) -> None:
            data["messages"][message_id] = {"state": "given_up", "at": _stamp(now)}

        self._update(now, change)

    def answers_today(self, thread_id: str, now: datetime) -> int:
        return int(self._load()["threads"].get(f"{_uk_day(now)}|{thread_id}", 0))
