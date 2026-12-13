# Email replies in the base: design

Date: 13 December 2026. Owner's decision the same day: email answering is built once in
clonway-cockpit and each agent switches it on, in place of a separate build per worker.

## Why

On 13 December 2026 the bookkeeper's persona began answering the operator's emails: a scheduled
check reads the persona's own mailbox, and a message addressed to the persona, from a sender on
an access list, that passes the sender checks, gets one threaded answer. That code (about 1,000
lines) lives in the bookkeeper. The owner wants the same for every agent with a mailbox, with
one Google group as the list of who is answered. Copying it into each worker would make five
copies of a safety gate. This design moves the general part into the base and leaves each
worker only what is its own: how it reaches its mailbox and how its persona answers.

## Goals

- One implementation of the gate, the record of handled messages, the access-list read and the
  check loop, used by every worker.
- A per-agent switch in the persona declaration. An agent without the switch answers nothing.
- Fail closed everywhere: an unreadable or malformed access list, a damaged record, or a missing
  declaration answers nobody.
- The bookkeeper moves onto the shared code with no change in behaviour.

## Non-goals

- No change to any worker's send rules. A worker's own rules can still refuse the ability.
- No shared Google sign-in. Each worker builds its own credentials and hands them in.
- No scheduling layer. Each worker calls the check from its own scheduled job or route.
- Changes to data (a residents list, a sheet) are never applied from an email. A worker that
  wants an emailed question to lead to a change sends a link to its own confirm page.

## Anti-goals

- An agent that answers a stranger. An agent that answers the same message twice. An agent that
  answers an automatic reply and starts a loop.

## Approaches considered

1. **Copy the bookkeeper's package into each worker.** Fastest for one worker; five copies of
   the gate within a month, each drifting. Rejected by the owner.
2. **Move everything, including mailbox access and Google credentials, into the base.** One
   place for all of it, but it forces every worker onto one credential method. Two workers have
   written rules that their sender must be a send-only sign-in for one mailbox and must not use
   delegation. Rejected: it would break those rules.
3. **Move the general part; workers hand in mailbox access and the turn (chosen).** The base
   owns the gate, record, access list, check loop and the per-agent switch, plus a ready-made
   Gmail mailbox for workers that have Google credentials for the persona's account and a
   ready-made turn for workers on the shared colleague engine. A worker with its own reader,
   sender or turn passes those in instead.

## The switch

A persona's TOML file gains one optional table:

```toml
[email_replies]
enabled = true
access_group = "agent-email-access@clonwaycare.co.uk"
```

`Persona` gains `email_replies: EmailRepliesSwitch` (default: not enabled). Loading is strict:
an unknown key in the table, `enabled = true` without `access_group`, or `enabled = true` on a
persona with no `email`, is a `PersonaError`. The persona's `email` is the mailbox that is read
and answered from.

## What the base provides (`clonway_cockpit.email_replies`)

- `gate.judge(msg, *, allowed, mailbox, answered_today) -> Verdict`: the sender checks, moved
  unchanged. Order of refusal reasons: `not_addressed`, `from_self`, `not_allowed`,
  `not_authenticated`, `on_behalf`, `auto_reply`, `too_many`, then `ok`. The message must name
  the mailbox in `To` (a `+suffix` on the local part is ignored; `Cc` does not count); have one
  `From`; the sender must be on the list; the first `Authentication-Results` header must be from
  `mx.google.com` with one `dmarc=pass` whose `header.from` is the sender's domain; no `Sender`
  header naming someone else; no automatic-reply headers; fewer than 10 answers in the thread
  that UK day.
- `words.own_words(body)`: the sender's own words with quoted text removed.
- `store.SeenStore(path)`: the record of handled messages and per-thread daily counts, with the
  "sending" mark written before any send, so a crash between send and record is settled by
  looking in Sent and never by sending again. A damaged record stops the check.
- `access_list.members(group, *, get)` and `live_get()`: the direct members of a Google group
  through the Cloud Identity API (`view=FULL`, users only), read as the worker's own service
  account. Anything unexpected raises `AccessListUnavailable`.
- `check.run(...)`: the loop. Headers are read first; a body is fetched only after the gate
  passes; one answer goes to the `From` address only, threaded, with `Reply-To` the mailbox.
- `check_for(persona, ...)`: the entry point a worker calls. It does nothing unless the
  persona's switch is on; reads the access group fresh; when the list cannot be read it answers
  nobody, stores nothing, and raises one error event per UK day.
- `gmail.GmailMailbox(credentials)`: a Gmail reader and threaded sender over Google credentials
  the worker supplies for the persona's own account (optional `google` extra).
- `turn.colleague_email_turn(colleague, model, role, tools)`: a turn built on the shared
  colleague engine, for workers whose persona already answers typed questions with it.
- `conformance`: a kit a worker's tests run against its own wiring: a stranger gets nothing, a
  member gets one answer, a second run answers nothing more, an unreadable list answers nobody.

## What a worker supplies

Its persona file with the switch; a mailbox reader and a sender (the base's `GmailMailbox`, or
its own); a turn (the base's, or its own); a folder for the record; a way to raise an error
event; and a scheduled job or route that calls `check_for`.

## Rollout

1. Release the base as v0.8.0.
2. The bookkeeper deletes its own gate, record, access list, words and loop, and calls the base.
   It keeps its turn, its confirm link and its reader and sender.
3. Admissions: the persona answers from its own account. This needs a new numbered send
   exception in that repository's rules, approved by the owner.
4. HR: the persona's sign-in can only send today. Reading its mailbox needs a new credential,
   approved by the owner.

## Left to the builder

File layout inside the package, test names, and the exact shape of the Gmail calls.
