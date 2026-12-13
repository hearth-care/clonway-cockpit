# Email replies

An agent with its own mailbox can answer email from the people on one Google group: a scheduled
check reads the agent's mailbox, and a message addressed to the agent, from a member of the
group, that passes the sender checks, gets one answer in its own thread. The safety gate, the
record of handled messages, the group read and the loop live here once, in
`clonway_cockpit.email_replies`, so every worker answers by the same rules. A worker supplies
only what is its own: how it reaches its mailbox and how its persona answers.

The feature is opt-in. Nothing changes for a worker until it adds the `[email_replies]` table to
a persona file and calls `check_for` from a scheduled job or route.

## The switch

A persona's TOML file gains one optional table:

```toml
[email_replies]
enabled = true
access_group = "access@example.test"
```

The persona's `email` is the mailbox that is read and answered from. Loading is strict: an
unknown key in the table (a misspelt `enabeld` included), `enabled = true` without an
`access_group`, or `enabled = true` on a persona with no `email` is a `PersonaError`, never a
quiet "off". A persona without the table answers nothing, and `check_for` on it returns `None`
without reading the mailbox, the group or the record.

## What the base provides

| Piece | What it does |
| --- | --- |
| `check_for(persona, ...)` | The entry point. One pass over the mailbox for one persona. |
| `gate.judge` | The sender checks (below). |
| `words.own_words` | The sender's own words, with quoted text removed. |
| `store.SeenStore` | The record of handled messages and each thread's answers that UK day. |
| `access_list.members`, `live_get` | The group's direct members through the Cloud Identity API, read as the worker's own service account (it needs the Groups Reader admin role). |
| `gmail.GmailMailbox`, `gmail.mailbox_for` | A Gmail reader and threaded sender over credentials the worker builds for the persona's own account. Needs the `google` extra. |
| `turn.colleague_email_turn` | A turn on the shared colleague engine, for a persona that already answers Chat questions with `run_turn`. |
| `conformance.run_email_reply_conformance` | The check a worker's tests run against its own wiring. |

A message is answered only when all of these hold, checked in this order: it names the agent's
address in `To` (a `+suffix` is ignored; `Cc` does not count); it is not from the agent itself;
the sender is in the group; the first `Authentication-Results` header is Google's and carries one
`dmarc=pass` for the sender's own domain; no `Sender` header names someone else; it is not an
automatic reply; and its thread has had fewer than 10 answers that UK day. The answer goes to the
`From` address only, in the same thread, with `Reply-To` the agent's address.

## What a worker supplies

Its persona file with the switch; a mailbox reader and a sender (`GmailMailbox`, or its own
objects with the same methods); a turn (`colleague_email_turn`, or its own function taking the
keywords `thread_id`, `own_words`, `quoted` and `user_email` and returning a `TurnResult`); a
folder for the record; a function `emit(kind, name, **fields)` that raises an error event where a
person will see it; and a scheduled job or route that calls `check_for`.

## Failing closed

Nothing in this package falls back to answering.

- **The group cannot be read** (no credentials, a refused call, a page without `memberships`, a
  membership without a type): nobody is answered, the mailbox is not searched, the record is not
  written, and one `email_replies.access_list_unreadable` error event is raised per UK day. The day
  is kept in `access-list-alert.json` in the record folder; a folder that refuses the write costs
  only a repeated alert.
- **The check itself fails** (a damaged record, a mailbox that cannot be searched, the record
  refusing a write): the check stops where it is, `check_for` raises one
  `email_replies.check_failed` error event carrying the exception's type name as `cause`, and
  returns `CheckOutcome(0, 0, 0, 1)`. A damaged record is left as it is for a person: starting it
  afresh would answer every message in the two-day search window a second time.
- **One message fails** (its body cannot be read, the model gives no answer): it is tried again on
  later runs, and after three failures the sender gets one short apology.
- **A crash between the send and the record**: a "sending" mark is written before every send, so
  the next run looks in the agent's own thread for the answer instead of sending again. If the
  thread cannot be read three times, the message is given up and an
  `email_replies.thread_unreadable` error event is raised.
- **The Gmail mailbox** raises `GmailShapeError` for any response it does not expect, refuses to
  send without a From identity or a thread, and refuses a header containing a line break. A
  message whose headers cannot be fetched during a search is left for the next run.

Answers never change data. A worker that wants an emailed question to lead to a change sends a
link to its own confirm page; the fixed paragraph `colleague_email_turn` adds to the prompt tells
the model never to say it has made a change.

## Wiring it

```python
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from clonway_cockpit.email_replies import check_for
from clonway_cockpit.email_replies.gmail import mailbox_for
from clonway_cockpit.email_replies.turn import colleague_email_turn
from clonway_cockpit.mail_identity import MailIdentity


def check_email(colleague, credentials, gateway, toolbox, emit_event):
    persona = colleague.persona
    mailbox = mailbox_for(credentials, sender=MailIdentity(persona.email, persona.name))
    return check_for(
        persona,
        now=datetime.now(UTC),
        reader=mailbox,
        turn=colleague_email_turn(colleague, model=gateway, role="email", tools=toolbox),
        send=mailbox.send,
        state_dir=Path("/mnt/state/email_replies"),
        emit=partial(emit_event, source="email_replies"),
    )
```

`credentials` are for the persona's own account with `gmail.readonly` and `gmail.send` (or
`gmail.modify`). A worker whose own rules forbid that sign-in passes its own reader and sender
instead. The record folder must survive between runs (a mounted bucket on Cloud Run).

## The conformance check

A worker's tests run its own wiring through the kit:

```python
from clonway_cockpit.email_replies.conformance import run_email_reply_conformance

def test_our_email_wiring_conforms():
    run_email_reply_conformance(lambda s: our_check(
        s.persona, now=s.now, reader=s.reader, turn=s.turn, send=s.send,
        state_dir=s.state_dir, emit=s.emit, read_group=s.read_group))
```

The kit checks five promises, each failure naming the one that broke: a stranger gets nothing
(no answer, no model turn, no body read); a member gets one answer, in their thread, to them only;
a second run with the same record answers nothing more; an unreadable list answers nobody,
searches nothing, writes no record and raises `email_replies.access_list_unreadable`; a damaged
record answers nobody, is left as it was and raises `email_replies.check_failed`.
