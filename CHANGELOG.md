# Changelog

All notable changes to clonway-cockpit. Workers pin release tags, not raw SHAs; see
docs/release-policy.md and docs/pin-sync.md.

The format is based on Keep a Changelog 1.1.0, and this project follows the
pre-1.0 rules documented in docs/release-policy.md.

Input renames on `reusable-ci.yml` are breaking changes for all callers.
Record them here and bump the release tag before merging.

## [Unreleased]

## [0.9.0] - 2026-12-17

### Added

- **A colleague tool may return a card.** `colleague_engine.ToolAnswer(text, card, fallback)` lets a
  `ColleagueTool` hand back one Google Chat `cardsV2` item beside its text. The model sees only the
  text; `TurnResult.card` and `card_fallback` carry the last card of the turn, and
  `LiveReply.finish(text, card=...)` applies it through an optional transport method
  `update_with_card(message_name, text, card)`. A transport without that method, and a tool that
  returns a plain string, behave exactly as before. If Chat refuses the card, `ColleagueChat`
  edits the reply into the answer followed by the tool's fallback text. See
  `docs/colleague-chat.md`.

## [0.8.0] - 2026-12-13

### Added

- **Email replies, opt-in (no behaviour change for any worker until it adds the persona table
  and calls `check_for`).** `clonway_cockpit.email_replies` lets an agent answer email from the
  members of one Google group, built once here so every worker answers by the same rules. It
  holds the sender gate (`gate.judge`), the sender's own words (`words.own_words`), the record of
  handled messages (`store.SeenStore`), the group read through the Cloud Identity API
  (`access_list.members`, `live_get`), the loop (`check.run`) and the entry point
  `check_for(persona, ...)`. Everything fails closed: an unreadable group answers nobody and
  raises one `email_replies.access_list_unreadable` error event per UK day; a damaged record or
  any other fault that stops the check answers nobody, raises `email_replies.check_failed` and
  returns `CheckOutcome(0, 0, 0, 1)`; a crash between a send and its record is settled from the
  agent's own thread, never by a second send. Ready-made parts for workers that want them:
  `gmail.GmailMailbox` and `gmail.mailbox_for` (a Gmail reader and threaded sender over
  credentials the worker builds; the `google` extra), `turn.colleague_email_turn` (a turn on the
  shared colleague engine) and `conformance.run_email_reply_conformance`, five promises a
  worker's tests run against its own wiring. See docs/email-replies.md.
- The persona switch: an optional `[email_replies]` table in a persona's TOML file
  (`enabled`, `access_group`), read into `Persona.email_replies` (`EmailRepliesSwitch`, off by
  default). Loading is strict: an unknown key, `enabled = true` without `access_group`, or on a
  persona with no `email`, is a `PersonaError`.

## [0.7.0] - 2026-12-12

### Changed

- **Every prompt built by `compose_system_prompt` now carries the fleet's writing rules (a
  behaviour change for every worker that composes a persona).** The owner asked on 12 December 2026
  that every agent write under the Unslop skill's rules. The composer now builds the soul,
  then `WRITING_RULES`, then the constitution, which stays last. **At the next pin bump a
  worker's chat replies and drafts change in style with no code change:** they open on the
  answer, drop closing offers of more help, use fewer bold labels and no em-dashes. In a trial
  on Gareth's made-up care home his replies came out 27% shorter with the same facts. The rules
  defer to the tone, greeting, sign-off and layout a soul asks for, and say that facts outrank
  every style rule. A worker test that pins the exact composed prompt needs updating; a prompt
  whose answer is not prose can pass `writing_rules=None` to get the old shape back.

### Added

- `clonway_cockpit.writing_rules`: `WRITING_RULES`, the one copy of the rules (about 300 words,
  our own wording of Unslop's catalogue and its fact-protection rules), and
  `with_writing_rules(prompt)`, which appends them to a prompt a worker builds without the
  composer. Wrapping twice is safe. Workers import the rules; none keeps its own copy.
- `clonway_cockpit.unslop.scan_prose(text)`: counts the machine-writing habits in a piece of
  text using two of Unslop's own scanner scripts, copied under `unslop/_vendor` with a notice of
  their source, commit and stated MIT licence. It returns a `ProseScan` with Unslop's hits and
  plain counts of words, em-dashes, bold spans and exclamation marks. It is for tests and
  evaluation runs; nothing scans or rewrites a live message.

## [0.6.0] - 2026-12-06

### Changed

- **There is no built-in fleet bucket any more (breaking for workers that relied on it).**
  The signal emitter, subscriber and handoff bridge, run telemetry and the audit log used to
  default to the live shared bucket's name. They now take the bucket from the `bucket=`
  argument, else the `CLONWAY_FLEET_BUCKET` environment variable, else nothing. **At the next
  pin bump, a worker that relied on the built-in bucket publishes nothing until it sets
  `CLONWAY_FLEET_BUCKET` or passes `bucket=`.** To tell: the log shows one info line, `no
  fleet bucket configured: reminders are not being published`, and the call returns a result
  whose `outcome` is `"not_configured"` (`emit_signals` returns an `EmitResult`, `poll` a
  `PollResult`, `flush_buffer` returns `False`; both new types are plain tuple/list subclasses,
  so existing code is unchanged). The fix is two lines: set `CLONWAY_FLEET_BUCKET=<your bucket>`
  in the service's environment, or pass `bucket="<your bucket>"` to the calls. Nothing raises
  and no keyword changed name or position; the `bucket` parameters are now `str | None = None`.
  The private `_BUCKET` constants in `signals.emit` and `obs` are gone.
- A failed upload or read is no longer silent. Credentials, permission and offline errors used
  to be logged at debug (or swallowed); every failure now logs one warning with the exception
  type and the object path, never the contents, and is reported as the call's `outcome`
  (`"failed"`) or, for `flush_buffer`, `False`. Nothing starts raising.
- **The save step (`confirm_apply`) now ignores unrelated keys (the one behaviour change for
  workers).** In a terminal, Enter, `a`/`A` and `y`/`Y` save; `n`/`N`, Esc and `q`/`Q`
  cancel; any other key used to cancel and is now ignored while the step keeps waiting.
  `y` previously cancelled, which contradicted the "[Y]es / [n]o" shown one screen earlier.
  Agent-mode gate behaviour (tokens, dry-run) is unchanged. Worker tests that end a save
  step with an arbitrary key to mean "decline" should send `n` or Esc.

- Quitting from Home now asks first. `q` shows "Quit <app>? [y]es / q" (kind `confirm`,
  `confirm_of: "quit"`); `y` or a second `q` quits and any other key goes back. Escape on
  Home does nothing. Agent mode keeps the one-key quit. **Worker tests that end Home with a
  single scripted `q` from a finite key list need a second `q` after the pin bump**; the
  "q forever" readers (`CockpitDriver`, the usual `_keys` helper) are unaffected.
- A capability opened from a multi-capability shelf menu returns to that menu when it
  finishes, not to Home.
- The shelf menu no longer draws the one-glyph usage notch (`▁`…`▇`) after each row.
- Pulse labels are padded to the longest label (minimum nine characters, as before), so
  long labels no longer run into their status.

### Added

- **One colleague experience in Chat.** New modules `colleague_engine` (a model turn with read
  tools: `ColleagueTool`, `ToolBox`, `run_turn`), `colleague_chat` (`ColleagueChat`, the shared
  direct-message conversation with live replies, memory, redelivery safety and the operator-only
  air-gap) and `colleague_conformance` (`assert_colleague_experience`, `ScriptedModel`,
  `harness_for`, `dm_event`, `added_event`) so every worker's Chat behaves the same and its tests
  can prove it. Nothing changes for a worker until it mounts them; see `docs/colleague-chat.md`.

- **Live replies: one Chat message per question.** A worker can now answer a Chat DM with a single
  message that starts as a placeholder ("…looking into it"), is edited in place with short progress
  lines while the agent works, and is finally edited into the plain-text answer, instead of leaving
  the placeholder behind and posting the answer as a second message. New modules `live_reply`
  (`LiveReply`, `run_live`, `report_progress`, `ToolProgress`, the three-method
  `LiveMessageTransport`) and `chat_text` (`to_chat_text`, which turns model Markdown into Chat's
  own formatting). `RestChatTransport` and `FakeChatTransport` gain `create_text`, `update_text` and
  `delete_message`. `ChatRouter` takes an opt-in `live_placeholder`; the shipped `--serve` app turns
  it on unless `CLONWAY_CHAT_LIVE_REPLIES` is `0` or `false`, and the `--fake` loop now prints the
  create and update steps. A redelivered Chat event reuses the same message. See
  `docs/live-replies.md`.

- Screens now use plain words for what a person sees ("latest" for the feed row, "same as typing" for the command chip, "before this can run" / "not ready yet" for checks, "guide" for the screen label). Agent frames and ids are unchanged. The public template and tests no longer name the real Google Cloud project.

- A pytest guard that keeps a worker's tests off live storage:
  `pytest_plugins = ["clonway_cockpit.testing.no_live_storage"]` in `tests/conftest.py` is the
  one line that switches it on. For every test it points `HOME` and the gcloud configuration at
  a temporary folder, clears `GOOGLE_APPLICATION_CREDENTIALS` and `CLONWAY_FLEET_BUCKET` (plus
  any variables listed in the `no_live_storage_env_vars` ini option), and makes building a
  Google Cloud Storage client fail the test unless it is marked `@pytest.mark.live_storage`.
  `clonway_cockpit.testing` is now a package; the existing import path is unchanged. New
  workers generated from `worker-template/` load it and read their bucket from their own
  `fleet_bucket` config setting.
- `clonway_cockpit.fleet_bucket` (`FleetStorageOutcome`, `resolve_fleet_bucket`),
  `obs.flush_buffer_outcome` and `obs.last_flush_outcome`, `GcsCursorStore.last_outcome`, and a
  `last_outcome` on the audit sink, to read what an upload did.

- Opt-in, default behaviour unchanged: `confirm_apply(..., review=(title, lines), question="")`
  draws its own review page with the footer "A or Enter saves · N or Esc cancels" (agent mode
  emits a `walk.review` frame first). `render_note` / `model_note` take `hint=` for the header's
  right-hand text. `render_walk_result` / `model_walk_result` take `links_heading=`; a host sets
  it once with `Host.links_heading`, a step per run with `data["result_links_heading"]`.
  `Host.show_usage=False` hides the Doctor "what you reach for" panel.
- Shelf letters now work inside a shelf menu (a menu's own item keys win). A typed question is
  drawn once (inside the frame) with only a `▸ ` cursor beneath it. A terminal result longer
  than the window is paged ("page 1 of 3 · space for more · any other key to return"); agent
  mode still receives every line.

- `BlastRadius(writes=False)` marks a read-only walk: its pre-flight is shown but runs on
  without "Continue? [Y]es / [n]o". The default is `True`, so existing walks are unchanged.
  It does not open a write path: any write still has to pass `confirm_apply`.
- When a walk reads a typed answer while the screen still shows its pre-flight (or an
  earlier prompt), the human cockpit first redraws the frame with the question
  (`render_input_prompt` / `model_input_prompt`, kind `walk.input`), so the operator no
  longer types under "Continue?". A screen the walk drew itself before asking is left up.
- A capability opened from a shelf menu re-reads the shelf when it returns, so the menu
  reflects capabilities the job added or removed.

### Fixed

- Pasting into the `/` filter kept only the first character when a worker runs Home
  without `run_cockpit`'s held raw session (xsource does): each key toggled raw mode with a
  flush that discarded the rest of the paste. Multi-byte characters (`£`, `é`) are now read
  whole as well, without blocking on, or swallowing the key after, a stray lead byte.

## [0.5.0] - 2026-10-18

### Added

- Opt-in `Host.act_during_refresh` for instant Home. Set, a key that acts no longer waits
  for the background capture ("finishing refresh…" for as long as the capture takes, about
  22 s in xbook): it acts at once on the Home on screen, the capture in flight is marked
  superseded and a follow-up capture starts when it ends. A worker key handled by
  `handle_extra_key` requests a background refresh instead of re-capturing on the main
  thread, and a Backspace pop-back Home is instant too (seeded from the Home just left,
  joining any capture already running). Results are still adopted on the main thread and
  only into Home. **Opting in means the worker's capture code can run on the background
  thread while a capability, walk or worker key runs on the main thread**, so the worker
  must tolerate that. Default (`False`) behaviour is unchanged; agent mode ignores it.
- Opt-in `Host.before_action_pending`: with `act_during_refresh`, when it returns True the
  shell paints Home marked "getting ready…" before running `before_action`, so a wait for
  deferred start-up work (such as secrets) is visibly a loading state.

## [0.4.0] - 2026-10-11

### Added

- Stable worker integration seams for nested cockpit screens: public
  `clonway_cockpit.shell` session/wrapper APIs (`PROGRESS_TICK`, `CallbackScreen`,
  `ShellSession`, `emit_model`, `show_and_wait`, `activate_need`, `run_home`,
  `activate_item`, `open_capability`, and `run_doctor`), plus opt-in
  `Host.activate_pill_with_session` and `Host.handle_extra_key_with_session` callbacks.
- Public `clonway_cockpit.walk` helpers (`PROGRESS_TICK`, `present`, `emit`, `await_key`, and
  `first_blocked_remedy`) and `clonway_cockpit.render_panels.DEFAULT_HELP_LINES` for generated
  and pinned workers.
- Scoped telemetry observation through `clonway_cockpit.obs.EventBufferScope`,
  `event_buffer`, and the test-only `isolated_event_buffers` seam without exposing private
  `ContextVar` state.
- `clonway_cockpit.viewport.Viewport`: pages taller than the terminal keep their header and
  key help pinned and scroll their middle with PgUp/PgDn (Home/End on an overflowing page),
  with a one-line note of how much is above and below; the selected `❯` row stays in view;
  a terminal resize repaints immediately. Workers opt in with
  `Viewport.attach(screen, console, read_key)`; the worker template does so.
- `clonway_cockpit.keys.PGUP`, `PGDN`, `HOME` and `END`.
- Instant Home, opt-in through four `Host` fields appended after the Doctor hooks.
  `provisional_state` returns a Home to paint at once (normally one the worker saved
  earlier); the shell marks it "refreshing…" under the header, runs the live capture on
  one background thread and swaps the live Home in without waiting for a key. Cursor
  keys, q, r and ? stay instant meanwhile; any other key first waits for the capture and
  its swap (showing "finishing refresh…" if that takes more than 0.2 s) and then acts on
  the live Home, so worker code never runs beside the capture. When it returns None, a
  framed loading page ticks off `startup_stages` as the capture reports them through the
  `walk.StageReporter` passed to `capture_state_background`. That callback does the slow
  work off the main thread and returns a function the loop runs on the main thread to
  finish; context variables the capture sets are carried back to the loop. A capture
  that raises leaves the previous Home up, marked "couldn't refresh — press r to retry".
  `before_action` runs before any key that may act, so a worker can finish deferred
  start-up work first. Returning to Home refreshes in the background too, so typed keys
  are no longer discarded on that path; a worker key handled by `handle_extra_key` still
  re-captures on the main thread so the row it acted on moves at once. Agent mode ignores all of this and only ever
  emits live `home` models. `CockpitState.freshness_note` carries the age line and
  appears in the Home model's `meta`.

### Fixed

- `keys.read_key` reads whole escape sequences. PageUp (`ESC [ 5 ~`) and similar keys were
  read as Esc, which screens treat as "back", and left a stray `~` keypress behind. Unmapped
  sequences (F-keys, Shift-arrows) are now skipped entirely.
- The Doctor screen treats Backspace as "back", like `q` and Esc and like the shelf menus.
  It previously ignored Backspace, or re-ran the checks when no fix was offered.
- Terminal-mode hardening for walks that ask for typed answers. Found on 10 October 2026
  while building a "Confirm a move-in" walk in auto-admissions, where typed answers
  silently came back as their defaults in the live TUI:
  - `keys.raw_mode()` is safe to enter twice. A nested entry is now a no-op that leaves the
    outer session in charge; before, it saved the already-raw terminal as the "cooked"
    state, so an inner `cooked_mode()` could not restore echo and the first exit released
    the session while the outer block was still running. `keys.cooked_mode()` windows nest
    too: only the outermost restores the cooked terminal and only its exit re-arms raw.
  - `prompts.make_clean_input_fn()` opens its own `cooked_mode()` window around each typed
    prompt, so a worker no longer has to remember to. Nothing to call differently: use
    `input_fn=make_clean_input_fn()` in `build_walk_ctx`. A worker that already wraps the
    returned function in `cooked_mode()` keeps working and can drop its wrapper.
  - `walk.confirm_apply()` discards keys buffered on the terminal immediately before it
    reads the gate key (human context only, one `tcflush`, no-op without a held raw
    session), so a keypress made before the review page was drawn can no longer confirm a
    write. Agent dry-run and the guarded-apply handshake are untouched.

  Workers pick this up by bumping their `clonway-cockpit` pin to the release that carries
  it (see `docs/pin-sync.md`); no code change is required. Known workaround sites to
  simplify once bumped: auto-admissions `src/xadmissions/cockpit/app.py` (a
  `cooked_input` wrapper around `make_clean_input_fn()`, and a comment explaining why
  `run_cockpit` must not enter `raw_mode()` itself) and auto-hr `src/xhr/cockpit/app.py`
  (lines 129-131 enter `raw_mode()` around `shell.run_cockpit`, which now holds the session
  itself: harmless on this release, a nested raw session on older ones).

### Upgrading a worker from v0.1.0

Added after the release, from the eight worker bumps made on 2026-10-11. None of these is a wire
change; all three are visible to a worker's own checks.

- **Type checking now covers this package.** `py.typed` has shipped since v0.2.0 and
  `WizardContext` is generic (`AnyWizardContext` is the unparameterised alias), so a worker's
  `mypy` starts checking calls it previously treated as `Any`. Expect a handful of annotation
  errors on first bump: `ctx` parameters typed `WizardContext` need `AnyWizardContext`, a
  default-argument lambda passed as `input_fn` needs a named function or a targeted ignore, and
  `equivalent_cli` is declared `str` although a cockpit-only capability may pass `None`.
- **Doctor probe rows carry two more fields.** Every row now includes `probe_id` and
  `evidence_revision` alongside `level` and `detail`. A test that compares a whole row for
  equality must compare only the fields it means.
- **The run-log buffer is reached through `event_buffer()`.** `clonway_cockpit.obs` is a package
  and the private `_RUN_BUFFERS` context variable now lives in `obs/_telemetry.py`, so a worker's
  `obs` wrapper that imported `clonway_cockpit.obs._RUN_BUFFERS` fails at runtime. Use
  `event_buffer(worker_id)`: `scope.owner` is true for the outermost session, `scope.events` is
  the buffer, and a nested session for the same worker joins the active one.

## [0.3.0] - 2026-07-02

### Added

- **`clonway_cockpit.chat_addon`** — stdlib Google Chat Workspace add-on edge for the persona
  transport: WSGI `/chat-events` app, explicit background executors, durable `FileSeenStore` dedup,
  Chat REST poster, Cloud Run metadata token supplier, env-wired `--serve`, and zero-Google `--fake`
  local loop.

- **Bounded per-persona thread memory** — `chat_memory.py` now compacts old turns into a bounded
  per-thread summary, replays summary + recent window context, writes private Facts atomically,
  supports whole-thread deletion via `python -m clonway_cockpit.chat_memory forget`, and wires memory
  into `chat_addon` with `CLONWAY_CHAT_MEMORY_DIR` and `--fake --memory-dir`.

## [0.2.0] - 2026-06-14

### Added

- **`clonway_cockpit.testing`** — pytest plugin that snapshots/restores the
  capability registry around each test. The framework suite now uses it
  autouse, and worker suites can opt in with
  `pytest_plugins = ["clonway_cockpit.testing"]`.

- **`Gateway.validate()`** — no-network startup checks for configured roles,
  required env vars, LiteLLM availability, and pricing/model mismatches.

- `WizardContext` is generic over the worker client type, with
  `AnyWizardContext` as the Python 3.12-compatible alias for loose call sites.

- pdoc API reference build via `make docs`, plus a CI docs job that deploys to
  GitHub Pages on pushes to `main`.

- **`clonway_cockpit.config`** — pydantic-backed worker config loader with YAML
  file loading, double-underscore env overlay, aggregated provenance errors, and
  the `SecretEnvName` convention. Optional dependency extra:
  `clonway-cockpit[config]`.

- **`clonway_cockpit.gsheets`** — injected-service Google Sheets helper with A1
  utilities, record shaping, append/update/batch-format calls, and 429/5xx retry
  handling. Credential resolution stays worker-owned.

- **`clonway_cockpit.obs` is now a package** (`obs/`). All existing imports
  (`from clonway_cockpit.obs import make_obs`, `from clonway_cockpit import obs`)
  continue to work unchanged — `__init__.py` re-exports the full prior public
  surface. The implementation moves to `obs/_telemetry.py`.

- **`clonway_cockpit.obs.runlog`** — per-worker JSONL run log extracted from the
  three identical worker copies (`xbook/xhr/xletter`). Public API:
  `default_runs_dir(worker_id)`, `new_run_file(run_id, *, runs_dir)`,
  `append(run_file, **entry)`, `hash_request(body)`, `Runlog` dataclass,
  `make_runlog(worker_id, *, runs_dir=None)`. Wire format is byte-identical to
  the originals (compact JSON separators, auto-injected `ts`, `sha256:` hash
  prefix).

- **`clonway_cockpit.obs.logsetup`** — idempotent root-logger setup for worker
  entrypoints and servers (`setup_logging(worker_id, *, level, runtime_env,
  quiet)`). Replaces scattered per-worker `logging.basicConfig` calls; stdlib-
  only; UTC format; level from `<WORKER_ID>_LOG_LEVEL` env-var or explicit arg.

- **`clonway_cockpit.uk_calendar`** — England & Wales bank-holiday and
  business-day utilities extracted from `Auto-Bookkeeper`. Data covers
  2024–2028 (verified 2026-06-11). Public API: `is_bank_holiday(d)`,
  `is_business_day(d)`, `next_business_day(d)`, `previous_business_day(d)`,
  `business_days_between(a, b)`, `horizon_needs_refresh(today, *, lead)`,
  `DATA_HORIZON`, `BankHolidayHorizonError`. Querying beyond `DATA_HORIZON`
  raises `BankHolidayHorizonError`; CI fails when the table has < 12 months of
  runway (the annual refresh reminder).

- **`clonway_cockpit.google_auth`** — shared optional-extra Google credential
  seam for Clonway workers. It covers token stores, credential resolution,
  locked refresh, interactive OAuth, and service-account/DWD construction while
  keeping the core package importable without Google dependencies.

- **`clonway_cockpit.signals.factory.SignalFactory`** — sealed worker-bound
  Signal construction and emission, with identity checks before flushing.

- Public `dedup_key(...)` and `urgency_from_due_at(...)` helpers. The private
  `_dedup_key(...)` and `_urgency_from_due_at(...)` aliases remain for one
  release and emit `DeprecationWarning`.

- Observable unknown-title fallback for factory-built Signals, including
  warn-once logging, `unknown_title_kinds=N` emit logging, and
  `CLONWAY_SIGNALS_STRICT_KINDS=1` for worker CI.

- **Signal subscription API** (`clonway_cockpit.signals.subscribe`) — cursor-based
  polling over the dated archive (`signals/<worker>/<date>/<run_id>.jsonl`).
  Public surfaces:
  - `Subscription` — what a consumer wants (worker filter, kind filter,
    min-urgency filter) and who it is (namespaces the cursor).
  - `Delivery` — one delivered `Signal` with `emitted_by_run` and `object_path`
    provenance fields for audit and dedup.
  - `CursorStore` (Protocol) — per-`(consumer_id, worker)` high-water mark.
    The cursor is an opaque token recording the latest date reached plus the
    run_ids processed within it, so listing is robust to the non-monotonic
    trailing `run_id` (no same-day emission is skipped); legacy bare-object-name
    cursors still decode.
  - `FileCursorStore` — local-state-directory backed cursor store (atomic
    write via rename; suitable for persistent workers).
  - `GcsCursorStore` — GCS-backed cursor store with generation-match
    precondition for stateless Cloud Run consumers.
  - `poll(sub, *, cursor_store, ..., on_delivery=None)` — returns
    `list[Delivery]` since the last cursor; callback consumers commit after
    `on_delivery` returns; degrades to `[]` on creds/offline.
  - See `docs/signal-bus.md` for the full consumption contract, Phase-B
    push-trigger recipe, and new-worker wiring checklist.

- **Handoff failure callbacks** (`clonway_cockpit.negotiation`) — programmatic
  hook for cross-worker handoff failures, closing the C19 audit item:
  - `HandoffFailure` dataclass — `task_id`, `initiator`, `counterparty`,
    `reason` (closed set: `"declined" | "stalled" | "parse_failed" |
    `"reflex_refused"`), `summary`, `occurred_at`.
  - `NegotiatedSpace.on_handoff_failed` — optional `Callable[[HandoffFailure],
    None]`; fires at each of the four failure paths (stall sweep, bare
    decline, origin-mismatch parse failure, refused reflex). Default `None`
    preserves existing behaviour exactly.
  - `failure_to_signal` (`clonway_cockpit.signals.bridge`) — reference bridge
    callback: emits `kind="anomaly.detected"` with `source_id=task_id` (stable
    per-task dedup) so failures enter the fleet bus.

- **Worker-template** — `signals/subscribe.py.jinja` scaffold with a commented
  `poll_signals()` example; opt-in per worker, off by default.

- **`clonway_cockpit.audit_log`** — metadata-only framework audit ledger for capability
  launches, write gates, reflex decisions, and approval delivery, with local JSONL storage,
  best-effort GCS mirroring, readback helpers, render/model ledger projections, and worker-template
  wiring.

### Changed

- Gateway pricing config is stricter: non-mapping pricing entries now raise
  `GatewayError` instead of being silently skipped.

- `clonway_cockpit.render` is now a permanent compatibility facade over split
  chrome, panel, and model implementation modules.

- Persona-platform delivery tables now use explicit delivery-rung columns, with
  tests for vocabulary and ladder order.

- **Worker template** now generates `src/<worker>/runlog.py` (a two-line shim
  over `obs.runlog.make_runlog`) and calls `setup_logging` from `main()` — new
  workers are born without hand-rolled logging setup or a local runlog copy.

- Calling `build_signals(...)` without `worker=` is deprecated. This release
  keeps the old `xbook` default with a `DeprecationWarning`; a future release
  will require the worker id explicitly.

- **`reusable-ci.yml`** — new public contract surface: a `workflow_call` reusable CI
  workflow for the fleet. Inputs: `lint-paths` (default `.`), `mypy-args` (default
  `src`), `pytest-args` (default `-q`), `prod-import-package` (default empty),
  `python-version` (default `3.12`), `runs-on` (default `ubuntu-latest`), and
  `uv-python-downloads` (default `automatic`; use `never` for workers that must
  use preinstalled Python). Jobs: `lint` (ruff + ruff-format + mypy), `test`
  (pytest), `prod-import` (conditional). Callers pin by release tag (`@v0.2.0`)
  or full SHA — never `@main`. See `docs/ci-adoption.md` for the per-worker
  adoption checklist.

- **`.pre-commit-config.yaml`** — fleet pre-commit baseline: trailing-whitespace,
  EOF fixer, check-added-large-files, check-merge-conflict, detect-private-key
  (pre-commit-hooks v6.0.0); ruff + ruff-format (ruff-pre-commit v0.15.17); mypy
  via `uv run` (uses the repo's own pinned mypy, not a hook venv). No pytest hook
  (fleet policy: full suite in CI only).

- **`worker-template/.pre-commit-config.yaml.jinja`** — stamps the pre-commit
  baseline into every new worker generated from the template.

- **`docs/ci-adoption.md`** — per-worker adoption checklist: divergence table for
  all 8 workers, caller shapes, gotchas, and mechanical steps.

- **`ci.yml`** — this repo's CI converted to a thin `workflow_call` caller
  (`uses: ./.github/workflows/reusable-ci.yml`). The `prod-import-package:
  clonway_cockpit` input enables the import-smoke job. The `concurrency` stanza
  and `gitleaks` job remain in the caller.

- **`worker-template/.github/workflows/ci.yml.jinja`** — rewritten as a thin caller
  (delegates to `reusable-ci.yml@{{ ci_rev }}`). Default worker inputs:
  `lint-paths: "src tests"`, `mypy-args: ""` (bare mypy, config-driven). Includes
  label guard (`run-ci`) and `merge_group` trigger matching the fleet's adopted shape.

### Fixed

- **Gateway telemetry now writes `model_usage.jsonl` atomically** (temp-sibling
  `os.replace`) instead of an in-place `open("a")` append. In-place appends to a
  GCSFuse-mounted file triggered 'stale file handle / generation mismatch' retry
  storms — the root cause of the 2026-06-11 xbook `xero sync` stall (~9 min blocked
  after the sync itself succeeded, exhausting the Cloud Run task timeout). The write
  is lock-guarded so the read-rewrite-rename keeps the atomicity the single-syscall
  append had under concurrent gateway calls.

## [0.1.0] - 2026-06-11

Retroactive baseline for the first tagged framework release. This section covers the
extraction history through the release-engineering implementation merge; at plan time,
`origin/main` had reached `8a53e3f`.

### Added

- Cockpit spine: extracted the shared walk machine, guarded `confirm_apply` write gate,
  capability registry, host threading, render primitives, adaptive page width, staged progress
  rendering, raw-mode hardening, live-log panel, navigation stack, and doctor UI affordances.
- Agent channel: added the agent-navigable cockpit contract, `ScreenModel` wire shape,
  headless `CockpitClient`, stdio serving path, template dogfood coverage, and contract checks
  that keep render/model projections in parity.
- Signals and telemetry: added the Signal model, app labels, emit helpers, horizon scanning,
  run telemetry, usage fan-in, and related worker-template signal tests.
- Worker template: added the generated-worker scaffold, local/job deploy shapes, born
  agent-navigable tests, generic home hooks, statutory hook consolidation, template smoke
  coverage, and Auto-Procurer/xsource planning docs.
- Approval and safety: added allowlist policies, autonomous write authorization boundaries,
  apply identity in awaiting-apply frames, approval delivery references, and conversation
  hardening around the money/write gate.
- Persona platform: added the model gateway, LiteLLM adapter, tool-use port, multimodal content
  parts, prompt-caching pass-through, persona identity, soul and constitution composition,
  shared/private/thread memory, group spaces, receptionist, colleague responder, chat transport,
  and public architecture/operator documentation.
- Cross-worker handoffs: added governed write support, negotiation spaces, per-space ledgers,
  plan composition, stall escalation, operator setup guidance, and delivery-truth docs.

### Changed

- Made agent navigability part of the repository contract in CLAUDE.md and README-adjacent docs,
  including the rule that page-framing `render_*` functions need matching `model_*` projections.
- Updated persona-platform docs repeatedly to match delivered behaviour and fleet adoption state.
- Added merge-queue CI triggering in the baseline history before the first release tag.

### Fixed

- Hardened the agent driver around broken pipes, EOF-preserving drains, quit handling, timeouts,
  dry-run authority, and AST-backed page detection.
- Fixed persona, approval, conversation, doctor, walk, render, and getting-started correctness
  gaps found during the pre-release rollout.
