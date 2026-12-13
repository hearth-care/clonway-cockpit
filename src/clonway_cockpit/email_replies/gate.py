"""Decides whether an incoming message may be answered, from headers alone."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from email.utils import getaddresses, parseaddr
from typing import Final, Literal

Reason = Literal[
    "ok",
    "not_addressed",
    "not_allowed",
    "from_self",
    "not_authenticated",
    "on_behalf",
    "auto_reply",
    "too_many",
]

MAX_ANSWERS_PER_THREAD_PER_DAY: Final = 10
_TRUSTED_AUTHSERV_ID: Final = "mx.google.com"
_AUTOMATIC_PRECEDENCE: Final = frozenset({"auto_reply", "bulk", "junk"})


@dataclass(frozen=True)
class Inbound:
    message_id: str
    thread_id: str
    from_addr: str
    to: tuple[str, ...]
    headers: Mapping[str, tuple[str, ...]]  # lower-cased names, every value of each


@dataclass(frozen=True)
class Verdict:
    reason: Reason
    sender: str | None


def _bare(address: str) -> str | None:
    bare = parseaddr(address)[1].strip().lower()
    return bare if "@" in bare else None


def _sole_sender(msg: Inbound) -> str | None:
    # Checked here rather than left to parseaddr, whose handling of a second address
    # depends on the interpreter's patch level.
    if len(msg.headers.get("from", ())) > 1:
        return None
    if len([a for _, a in getaddresses([msg.from_addr]) if a]) != 1:
        return None
    return _bare(msg.from_addr)


def _addressed_to(msg: Inbound, mailbox: str) -> bool:
    # A "+suffix" is dropped so replies to the signed addresses sent before 13 Dec 2026 still
    # count; the suffix proves nothing, the sender checks do the work.
    target = _bare(mailbox)
    for recipient in msg.to:
        bare = _bare(recipient)
        if bare is None:
            continue
        local, _, domain = bare.rpartition("@")
        if f"{local.partition('+')[0]}@{domain}" == target:
            return True
    return False


def _sent_on_behalf(msg: Inbound, sender: str) -> bool:
    # A Sender header that differs from From means a service wrote the mail in the allowed sender's
    # name (a calendar invitation, say), so it is not an allowed sender asking.
    return any((_bare(value) or value) != sender for value in msg.headers.get("sender", ()))


def _without_comments_and_quotes(value: str) -> str | None:
    """``value`` with every quoted string and (nested) parenthesised comment blanked out.

    Both can carry text an outsider controls (an envelope sender, an ARC seal), so no
    result is ever read from inside one. None when a quote or comment is left open.
    """
    out: list[str] = []
    depth = 0
    quoted = False
    escaped = False
    for ch in value:
        if escaped:
            escaped = False
        elif depth:
            if ch == "\\":
                escaped = True
            elif ch in "()":
                depth += 1 if ch == "(" else -1
                if depth == 0:
                    out.append(" ")
        elif quoted:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
                out.append(" ")
        elif ch == '"':
            quoted = True
        elif ch == "(":
            depth = 1
        else:
            out.append(ch)
    return None if depth or quoted else "".join(out)


def _authenticated(msg: Inbound, *, domain: str) -> bool:
    # Gmail adds its own result above anything the sender supplied, so only the first
    # header written by mx.google.com counts; any other authserv-id is the sender's
    # own claim and is ignored.
    for value in msg.headers.get("authentication-results", ()):
        stripped = _without_comments_and_quotes(value)
        if stripped is None:
            return False
        clauses = stripped.split(";")
        serv = clauses[0].split()
        if not serv or serv[0].lower() != _TRUSTED_AUTHSERV_ID:
            continue
        dmarc = [c.split() for c in clauses[1:] if c.split()[:1] and _method(c) == "dmarc"]
        if len(dmarc) != 1:
            return False
        first, *properties = dmarc[0]
        if first.partition("=")[2].lower() != "pass":
            return False
        header_from = [
            p.partition("=")[2] for p in properties if p.lower().startswith("header.from=")
        ]
        return len(header_from) == 1 and header_from[0].lower() == domain
    return False


def _method(clause: str) -> str:
    return clause.split()[0].partition("=")[0].lower()


def _automatic(msg: Inbound) -> bool:
    for value in msg.headers.get("auto-submitted", ()):
        if value.strip().lower() != "no":
            return True
    return any(
        value.strip().lower() in _AUTOMATIC_PRECEDENCE
        for value in msg.headers.get("precedence", ())
    )


def judge(msg: Inbound, *, allowed: frozenset[str], mailbox: str, answered_today: int) -> Verdict:
    sender = _sole_sender(msg)
    if not _addressed_to(msg, mailbox):
        return Verdict("not_addressed", sender)
    if sender is not None and sender == _bare(mailbox):
        return Verdict("from_self", sender)
    if sender is None or sender not in {o.strip().lower() for o in allowed}:
        return Verdict("not_allowed", sender)
    if not _authenticated(msg, domain=sender.rpartition("@")[2]):
        return Verdict("not_authenticated", sender)
    if _sent_on_behalf(msg, sender):
        return Verdict("on_behalf", sender)
    if _automatic(msg):
        return Verdict("auto_reply", sender)
    if answered_today >= MAX_ANSWERS_PER_THREAD_PER_DAY:
        return Verdict("too_many", sender)
    return Verdict("ok", sender)
