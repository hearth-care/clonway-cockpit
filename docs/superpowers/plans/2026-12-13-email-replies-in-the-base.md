# Email replies in the base: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One shared implementation of "an agent answers an allow-listed sender's email", switched on per agent in its persona file.

**Architecture:** A new package `src/clonway_cockpit/email_replies/` holds the gate, the record, the access-list read, the check loop and the entry point `check_for`. Mailbox access and the persona's turn are passed in; the base also ships a Gmail mailbox and a colleague-engine turn for workers that want them. `Persona` gains an `[email_replies]` switch.

**Tech Stack:** Python 3.12, stdlib only in the core; `google-auth` and `google-api-python-client` behind the existing `google` extra; pytest.

**Spec:** `docs/superpowers/specs/2026-12-13-email-replies-in-the-base-design.md`

**Source being moved:** the bookkeeper's package at `/Users/olliepage/Developer/_worktrees/occupancy/auto-bookkeeper-fees/src/xbook/email_replies/` and its tests at `/Users/olliepage/Developer/_worktrees/occupancy/auto-bookkeeper-fees/tests/email_replies/` (branch `claude/milo-email-access-group`, commit `6ff9cdc48`). Read-only: copy from it, never edit it.

## Global Constraints

- The core package imports nothing outside the standard library and `clonway_cockpit`. Google imports happen inside functions, as in the source.
- No worker names, persona names or real addresses in code or tests. Tests use `agent@example.test`, `owner@example.test`, `stranger@example.test`, `access@example.test`.
- Fail closed: every unexpected shape raises or refuses; nothing falls back to answering.
- Behaviour of `gate.judge`, `words.own_words`, `SeenStore` and the loop is unchanged from the source apart from the renames listed in each task. Port the source's tests with them; a ported test may change only its imports, names and addresses.
- Refusal reason renames: `from_milo` -> `from_self`, `not_operator` -> `not_allowed`. Parameter rename: `operators` -> `allowed`.
- Verification for every task: `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`.
- Commits: no trailers, no generated-with footer. Local git identity only.

## Review Focus

- A persona file with the switch misspelt (`enabeld = true`) must fail to load, not load as "off".
- `check_for` on a persona whose switch is off must not read the mailbox or the group at all.
- A group read that returns a page without `memberships`, or a membership without `type`, must not produce a partial list that answers someone.
- A crash after the send and before the record must not send a second answer on the next run.
- A message whose `To` holds the mailbox only in `Cc` must not have its body fetched.

---

### Task 1: The switch on the persona

**Files:**
- Modify: `src/clonway_cockpit/persona.py`
- Modify: `docs/personas.md`
- Test: `tests/test_persona.py` (add to the existing file; create if absent)

**Interfaces:**
- Produces: `EmailRepliesSwitch(enabled: bool = False, access_group: str = "")` (frozen dataclass, exported from `clonway_cockpit.persona`); `Persona.email_replies: EmailRepliesSwitch` (default `EmailRepliesSwitch()`).

- [x] **Step 1: Write failing tests** in `tests/test_persona.py`:
  - `test_a_persona_without_the_table_has_email_replies_off`: `Persona.from_dict({"handle": "ada", "name": "Ada Marsh", "domain": "books"}).email_replies == EmailRepliesSwitch()` and `.enabled is False`.
  - `test_the_table_switches_email_replies_on`: with `email="agent@example.test"` and `email_replies={"enabled": True, "access_group": "access@example.test"}` the switch is `EmailRepliesSwitch(True, "access@example.test")` (group lower-cased and stripped).
  - `test_an_unknown_key_in_the_table_is_refused`: `{"enabeld": True}` raises `PersonaError`.
  - `test_enabled_needs_an_access_group`, `test_enabled_needs_the_persona_email`, `test_enabled_must_be_a_boolean` (`"yes"` raises), `test_the_table_must_be_a_table` (a string raises): each raises `PersonaError`.
  - `test_load_persona_reads_the_table_from_toml`: a TOML file with the `[email_replies]` table loads the switch.
- [x] **Step 2: Run** `uv run pytest tests/test_persona.py -q`; expect the new tests to fail.
- [x] **Step 3: Implement** `EmailRepliesSwitch` and its parsing in `Persona.from_dict` (a private `_email_replies(data, email) -> EmailRepliesSwitch`). Update the module docstring's sentence about carrying no capability: the persona carries no domain capability, but it does declare which shared abilities are switched on.
- [x] **Step 4: Document** the table in `docs/personas.md` (the three-line TOML example from the spec and the strict-loading rules).
- [x] **Step 5: Run the four verification commands; commit** `Persona: an [email_replies] switch`.

### Task 2: The gate, the words and the record

**Files:**
- Create: `src/clonway_cockpit/email_replies/__init__.py`, `gate.py`, `words.py`, `store.py`
- Test: `tests/email_replies/__init__.py` (only if the suite's layout needs it), `tests/email_replies/test_gate.py`, `test_words.py`, `test_store.py`

**Interfaces:**
- Produces: `gate.Inbound`, `gate.Verdict(reason, sender)`, `gate.judge(msg: Inbound, *, allowed: frozenset[str], mailbox: str, answered_today: int) -> Verdict`; `words.own_words(body: str) -> str`; `store.SeenStore(path: Path)` with the source's methods unchanged; `store.MAX_FAILURES`.

- [x] **Step 1: Port the tests** `test_gate.py`, `test_words.py`, `test_store.py` from the source tests, changing imports to `clonway_cockpit.email_replies`, the reason names and parameter name per Global Constraints, and every address to the `example.test` addresses.
- [x] **Step 2: Run** `uv run pytest tests/email_replies -q`; expect import errors.
- [x] **Step 3: Port** `gate.py`, `words.py`, `store.py` from the source. `store.py` used `xbook.atomic`; replace it with `clonway_cockpit.obs.atomicio.atomic_write_bytes` for the write and keep the source's lock file behaviour with `fcntl.flock` on the lock path. Remove every bookkeeper-specific name from comments and log lines ("Milo" -> "the agent").
- [x] **Step 4: Run the four verification commands; commit** `Email replies: the gate, the sender's own words and the record`.

### Task 3: The access list, the loop and the entry point

**Files:**
- Create: `src/clonway_cockpit/email_replies/access_list.py`, `check.py`, `entry.py`; export `check_for`, `CheckOutcome`, `TurnResult`, `AccessListUnavailable` from `__init__.py`
- Test: `tests/email_replies/test_access_list.py`, `test_check.py`, `test_entry.py`

**Interfaces:**
- Consumes: Task 1 `Persona.email_replies`; Task 2 `judge`, `own_words`, `SeenStore`.
- Produces:
  - `access_list.members(group: str, *, get: Get) -> frozenset[str]`, `access_list.live_get() -> Get`, `AccessListUnavailable`.
  - `check.Message` and `check.Thread` as `typing.Protocol`s naming exactly the attributes the loop reads (`message_id`, `thread_id`, `from_addr`, `to`, `subject`, `body_text`, `received_at`, `rfc822_message_id`, `headers`; `Thread.messages`), so a worker's own frozen dataclasses satisfy them without conversion.
  - `check.MailboxReader` Protocol (`search_messages`, `get_message`, `get_thread`) as in the source.
  - `check.TurnResult(text: str, ok: bool)`; `Turn = Callable[..., TurnResult]` called with keywords `thread_id`, `own_words`, `quoted`, `user_email`.
  - `check.run(*, now, reader, turn, send, store, allowed, mailbox, emit) -> CheckOutcome` where `emit: Callable[..., None]` is called as `emit(kind, name, **fields)` in place of the source's `obs_event`.
  - `entry.check_for(persona: Persona, *, now: datetime, reader: MailboxReader, turn: Turn, send: Callable[..., Any], state_dir: Path, emit: Callable[..., None], read_group: Callable[[str], frozenset[str]] | None = None) -> CheckOutcome | None`. Returns `None` and touches nothing when `persona.email_replies.enabled` is false. Otherwise: `read_group` defaults to `lambda g: members(g, get=live_get())`; on `AccessListUnavailable` it answers nobody, writes nothing to the record, and emits `("error", "email_replies.access_list_unreadable", cause=<type name of the cause>)` at most once per UK day, using marker file `state_dir / "access-list-alert.json"` whose write is guarded against `OSError`, then returns `CheckOutcome(0, 0, 0, 0)`. The record is `SeenStore(state_dir / "seen.json")`. The mailbox is `persona.email` lower-cased.

- [x] **Step 1: Port the tests** `test_access_list.py` and `test_check.py` from the source with the renames; the source's CLI tests for the unreadable list (in the bookkeeper's `tests/email_replies/test_cli.py` or similar: find the tests that assert the once-a-day alert and the guarded marker) become `test_entry.py` against `check_for`. Add:
  - `test_a_persona_with_the_switch_off_reads_nothing`: reader and `read_group` are fakes that fail the test if called; result is `None`.
  - `test_an_empty_group_answers_nobody`.
  - `test_cc_only_mail_never_has_its_body_fetched` (already in the source; keep it).
- [x] **Step 2: Run**; expect failures.
- [x] **Step 3: Port** `access_list.py` (drop the env-var reading: the group comes from the persona) and `check.py`; write `entry.py`. `live_get` keeps the source's method (the worker's own default credentials, scope `https://www.googleapis.com/auth/cloud-identity.groups.readonly`) but must not import `httpx`: use `google.auth.transport.requests.AuthorizedSession`, imported inside the function, and send the header `x-goog-user-project` only when the credentials report a `quota_project_id`.
- [x] **Step 4: Run the four verification commands; commit** `Email replies: the access list, the check and the per-agent entry point`.

### Task 4: A Gmail mailbox, a colleague turn and the conformance kit

**Files:**
- Create: `src/clonway_cockpit/email_replies/gmail.py`, `turn.py`, `conformance.py`
- Create: `docs/email-replies.md`
- Modify: `CHANGELOG.md`, `pyproject.toml` (version `0.8.0`), `uv.lock` (via `uv lock`), `docs/pin-sync.md` ("Supported:" line to v0.8.0)
- Test: `tests/email_replies/test_gmail.py`, `test_turn.py`, `test_conformance.py`

**Interfaces:**
- Consumes: Task 3 protocols and `check_for`.
- Produces:
  - `gmail.GmailMailbox(service)` where `service` is a Gmail API resource (`googleapiclient.discovery.build("gmail", "v1", credentials=...)`), plus `gmail.mailbox_for(credentials) -> GmailMailbox` which builds it (import inside the function). Methods: `search_messages(query, *, max_results=50, skip=None)` returning headers-only messages (`format="metadata"`, every header kept, header names lower-cased, repeated headers kept in order as a tuple), `get_message(message_id)` with the plain-text body, `get_thread(thread_id)`, and `send(*, to, subject, body, thread_id, in_reply_to, references, reply_to, sender)` which builds the message with `clonway_cockpit.mail.build_message`/`to_raw` where they fit and sends it in the thread. Dataclasses `gmail.GmailMessage`, `gmail.GmailThread` satisfying the Task 3 protocols.
  - `turn.colleague_email_turn(colleague, *, model, role, tools, max_rounds=8) -> Turn`: runs `colleague_engine.run_turn` with the colleague's system prompt plus one fixed paragraph saying the answer is an email (plain text, no Chat formatting, never promises a change was made), with the sender's own words as the user text and the quoted text as context. Returns `TurnResult(text, ok=True)`; an `EmptyAnswer` or any exception from the model returns `TurnResult("", ok=False)`.
  - `conformance.run_email_reply_conformance(make: Callable[[Scenario], CheckOutcome | None]) -> None` with the four scenarios named in the spec, each asserting on a fake mailbox the kit supplies. Mirror the style of `colleague_conformance.py`.

- [x] **Step 1: Write failing tests**: `test_gmail.py` against a fake service object that records calls (search asks for `format="metadata"`; a repeated `Authentication-Results` header is kept as two values in order; `send` posts `threadId` and the `In-Reply-To`, `References`, `Reply-To` headers); `test_turn.py` with a fake model (answer text passes through; an empty answer gives `ok=False`); `test_conformance.py` running the kit against `check_for` wired to fakes, and against a deliberately broken wiring that answers strangers, which the kit must fail.
- [x] **Step 2: Run**; expect failures.
- [x] **Step 3: Implement** the three modules.
- [x] **Step 4: Write** `docs/email-replies.md` (what the base provides, what a worker supplies, the persona switch, the fail-closed rules, a twenty-line wiring example) and the `CHANGELOG.md` entry under `[0.8.0] - 2026-12-13` (Added: email replies; the persona switch). Bump the version and run `uv lock`.
- [x] **Step 5: Run the four verification commands and any docs tests; commit** `Email replies: Gmail mailbox, colleague turn, conformance kit; release 0.8.0`.

---

## What happened (13 December 2026)

All four tasks were built and each passed an independent review with nothing to fix. Changes
from the plan as written:

- The access-list read is stricter than the bookkeeper's original: a membership of an
  unrecognised shape makes the whole list unavailable, where the original skipped it. Known
  non-sender member types (groups, service accounts) are still skipped.
- `check_for` catches any failure of the check itself (a damaged record included), raises one
  `email_replies.check_failed` error event and reports one failure, so no worker has to remember
  to wrap it.
- `GmailMailbox` takes the sending identity once, when it is built; a header-read failure on one
  message leaves that message for the next run.
- The shared reader and gate were run read-only against a real mailbox: a listed sender's message
  passed and an unlisted sender's was refused. Sending through `GmailMailbox.send` has not yet
  been run against a live mailbox; the first worker to use it proves it.
- `docs/pin-sync.md` now says v0.8.0 is supported while its recipe still shows v0.4.0, because a
  test pins that line. Left for the pin-automation work.
