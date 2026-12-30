# Unslop Writing Rules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Every fleet agent writes its chat replies, email drafts, letters and summaries under one shared block of Unslop-derived writing rules, checked in testing with Unslop's own scanner.

**Architecture:** The rules block and a copy of two Unslop scanner scripts live in `clonway-cockpit`. The shared prompt composer adds the block between an agent's character and the mandatory safety rules; `with_writing_rules` adds it to prompts built elsewhere. Each worker takes framework release 0.7.0 and applies the helper where it bypasses the composer.

**Tech Stack:** Python 3.12, uv, pytest, ruff, mypy. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-12-unslop-writing-rules-design.md`

## Global Constraints

- The rules text is the block the owner approved in the doc, character for character. No worker holds its own copy; all import `clonway_cockpit.writing_rules.WRITING_RULES`.
- The mandatory safety rules stay last in every composed prompt.
- Copied Unslop files change only in their import lines. Source commit `0f4a07f5ca8bb400b4d4450b00d67c6e4a30b85a`.
- No live scanning or rewriting. `scan_prose` is called only from tests and evaluation scripts.
- Workers pin the release tag `v0.7.0`, never a branch or raw commit. `pyproject.toml` and `uv.lock` change in one commit.
- No real supplier, resident, staff or family name in any test, fixture or sample. Made-up firms and Ofcom drama numbers only.
- Commits as Milo Garth, no co-author trailer, no generated-with footer. Work on a `claude/*` branch in a worktree on the internal drive; virtual environments and uv cache on the SSD.
- auto-procurer: drafts only, never rewrite an existing Gmail draft, do not edit `src/xsource/chat/live.py`, `doing_tools.py`, `cli/watcher.py` or `evals/gareth/questions.toml`.
- A merge that deploys goes one repository at a time, never while another session's deploy is running.

## Review Focus

1. A caller passes `writing_rules=None` or `""`: the composed prompt has character and safety rules with no empty section or doubled separator. (Task 1 test.)
2. Text with nothing to scan (empty, one word, only a code block): `scan_prose` returns zero hits and does not raise. (Task 2 test.)
3. A reply that quotes someone else's words in double quotes, or shows code: the quoted span is not counted against the agent. (Task 2 test.)
4. A prompt whose answer is structured (Gareth's quote request returns JSON with prose fields): the block must not break the structure. (Task 4 real-model run.)
5. The secretary's `draft()` is reused by jobs that return data, not prose: the block goes into the instructions for email drafts, never inside `draft()`. (Task 9 test.)
6. A worker's own style notes that contradict the block (marketer voice file): the precedence line makes the block win, and the example voice file no longer asks for the contradiction. (Task 10 test.)

---

## Part A: clonway-cockpit (this repository, one pull request)

### Task 1: The rules block and the composer

**Files:**
- Create: `src/clonway_cockpit/writing_rules.py`
- Modify: `src/clonway_cockpit/persona_soul.py` (`compose_system_prompt`)
- Test: `tests/test_writing_rules.py`, `tests/test_persona_soul.py`

**Interfaces:**
- Produces: `WRITING_RULES: str`; `with_writing_rules(prompt: str, *, rules: str = WRITING_RULES) -> str`; `compose_system_prompt(soul: str, *, constitution: str = DEFAULT_CONSTITUTION, writing_rules: str | None = WRITING_RULES) -> str`.

- [x] **Step 1: Failing tests**

```python
def test_rules_open_with_scope_and_end_with_no_invented_personality():
    assert WRITING_RULES.startswith("How you write. These rules apply to every message, email,")
    assert "Facts outrank every rule above." in WRITING_RULES
    assert WRITING_RULES.rstrip().endswith("opinions or feelings to sound human.")

def test_with_writing_rules_appends_after_the_prompt():
    out = with_writing_rules("You draft letters.")
    assert out.startswith("You draft letters.")
    assert out.rstrip().endswith(WRITING_RULES.strip())

def test_with_writing_rules_is_idempotent():
    once = with_writing_rules("You draft letters.")
    assert with_writing_rules(once) == once

def test_composer_orders_character_then_writing_rules_then_safety_rules():
    prompt = compose_system_prompt("You are Milo, the bookkeeper.")
    assert prompt.index("You are Milo") < prompt.index("How you write.") < prompt.index("non-negotiable")

@pytest.mark.parametrize("off", [None, "", "   "])
def test_composer_without_writing_rules_matches_the_old_shape(off):
    prompt = compose_system_prompt("You are Milo.", writing_rules=off)
    assert "How you write." not in prompt
    assert prompt.count("---") == 2  # the one existing separator line
```

- [x] **Step 2: Run, expect failure** — `uv run pytest tests/test_writing_rules.py tests/test_persona_soul.py -q`
- [x] **Step 3: Implement.** `WRITING_RULES` is the block from the spec's doc, with a module docstring crediting Unslop and naming the commit. `with_writing_rules` returns the prompt unchanged when the rules are already in it. The composer places the block between the soul and the existing separator.
- [x] **Step 4: Run, expect pass.**
- [x] **Step 5: Commit.**

### Task 2: Unslop's scanner, copied in, behind `scan_prose`

**Files:**
- Create: `src/clonway_cockpit/unslop/__init__.py`, `src/clonway_cockpit/unslop/_vendor/__init__.py`, `_vendor/banned_phrase_scan.py`, `_vendor/structure_scan.py`, `_vendor/_lang.py`, `_vendor/readability_metrics.py`, `_vendor/NOTICE.md`
- Modify: `pyproject.toml` (ruff `extend-exclude` and a mypy override for `clonway_cockpit.unslop._vendor.*`)
- Test: `tests/test_unslop_scan.py`

**Interfaces:**
- Produces: `scan_prose(text: str, *, genre: str = "prose") -> ProseScan`; frozen dataclass `ProseScan(words: int, phrase_hits: tuple[dict, ...], structure_flags: tuple[dict, ...], em_dashes: int, bold_spans: int, exclamation_marks: int)` with property `hits -> int` (phrase hits plus structure flags) and `summary() -> str` of the form `words=52 unslop_hits=3 em_dashes=1 bold=2 exclamations=0`.

- [x] **Step 1: Failing tests**

```python
SLOPPY = ("Here's the thing: this boiler plays a vital role in the home. "
          "It is not only old but also noisy. At the end of the day, the numbers speak for themselves.")
PLAIN = "The boiler was serviced on 10 September 2026. The next service is due on 10 March 2027 and costs £200."

def test_sloppy_text_is_flagged_and_plain_text_is_clean():
    assert scan_prose(SLOPPY).hits >= 4
    assert scan_prose(PLAIN).hits == 0

def test_counts_are_plain_arithmetic():
    scan = scan_prose("**Due:** 10 March — ring them! Thanks!")
    assert (scan.em_dashes, scan.bold_spans, scan.exclamation_marks) == (1, 1, 2)

@pytest.mark.parametrize("text", ["", "   ", "Yes.", "```\nrobust synergy\n```"])
def test_nothing_to_scan_is_zero_hits(text):
    assert scan_prose(text).hits == 0

def test_quoted_words_are_not_counted_against_the_writer():
    assert scan_prose('The supplier wrote "at the end of the day we offer synergy" in the quote.').hits == 0

def test_vendored_files_match_the_recorded_originals_apart_from_imports():
    # NOTICE.md lists each original's sha256; restoring the two original import lines
    # recorded there must reproduce that hash.
```

- [x] **Step 2: Run, expect failure.**
- [x] **Step 3: Copy the four files from the scratch copies fetched at the source commit; replace each `HERE`/`sys.path.insert` pair and bare `from _lang import` / `from readability_metrics import` with package-relative imports. Write `NOTICE.md` (source URL, commit, date read, the licence as the README states it, sha256 per original, the import change). Write `scan_prose`.**
- [x] **Step 4: Run, expect pass; `uv run ruff check . && uv run ruff format --check . && uv run mypy`.**
- [x] **Step 5: Commit.**

### Task 3: Release 0.7.0

**Files:** `CHANGELOG.md`, `pyproject.toml`, `uv.lock`

- [x] **Step 1:** Move the Unreleased notes into `## [0.7.0] - 2026-12-12`. The entry says, first, that every prompt built by `compose_system_prompt` now carries the writing rules, so a worker's replies change in style at its next pin bump; then names `with_writing_rules`, `clonway_cockpit.unslop.scan_prose`, and `writing_rules=None` as the way out.
- [x] **Step 2:** `version = "0.7.0"`; `uv lock`.
- [x] **Step 3:** Full gate: `uv run pytest -q`, ruff, mypy. Label the pull request `run-ci`; all checks green on the head commit.
- [x] **Step 4:** Merge; confirm the release workflow created tag `v0.7.0`.

---

## Part B: one pull request per worker

Every worker task has the same four deliverables, so they are stated once:

1. **Pin:** `clonway-cockpit` at `rev = "v0.7.0"`, `uv lock`, both files in one commit, framework delta noted in the pull request body.
2. **Rules reach every prose prompt** named in the task, with a test per prompt asserting `"How you write."` is in the instructions the model receives (drive the function that builds the prompt; do not assert on a constant).
3. **Before-and-after:** a real-model run on made-up data with the pin at the old and the new state, each output scored with `scan_prose(...).summary()`, the pair of outputs and scores pasted into the pull request body. Facts in the "after" must match the "before".
4. **Gate:** the repository's own full verification on the head commit, recorded in the pull request.

### Task 4: auto-procurer (Gareth)

Prose prompts: chat (`load_gareth` → composer) and quote-request emails (`build_outreach_system_prompt` → composer). Both arrive through the pin; no source edit to the protected files. Add tests in `tests/` that `load_gareth().system_prompt` and `build_outreach_system_prompt()` contain the block. Before-and-after: `evals/gareth/run.py` over ids `greeting-no-card,no-draft-offer,electrician-job,like-for-like,refuse-email,overdue-all,notice-telecoms,add-equipment`, plus two made-up quote requests through `build_quote_request` (confirms the JSON structure survives). Gate: `uv run pytest -q`, ruff, mypy; dispatch `ci.yml` on the branch.

### Task 5: auto-admissions (Parvine)

Composer covers chat. Apply `with_writing_rules` to: `admission_brief.py` SYSTEM, `bespoke_response.py` PROMPT, `caller_lookup_llm.py`, `thank_you_llm.py`, `referral_llm.py` (the two summary prompts), `indeed_rules.py` verdict prompt. Deploy is manual and traffic is pinned: release from main, then `update-traffic`.

### Task 6: auto-inspector (Maud)

`governance/care_questions.py` loads `config/souls/maud-care-questions.md` raw: wrap it with `with_writing_rules` where the system prompt is built. Terminal chat arrives through the composer. Merge is pre-approved by the owner (decision 5) once tests pass and the sample is in the pull request.

### Task 7: auto-hr (Penny)

Composer covers `chat/live_chat.py`. Chat is off in production (`XHR_LIVE_CHAT`); the sample is a local run. No change to fixed-wording emails and cards.

### Task 8: auto-bookkeeper (Milo)

Pin moves from `v0.5.1`. Before anything else confirm, in the deployed service's configuration, that `CLONWAY_FLEET_BUCKET` is set or every emitter call passes `bucket=`; if neither, stop and report. Apply `with_writing_rules` to: the `config/milo.yaml` system prompt where `server/milo_runner.py` sends it, `chat_digest/prompts.py` NARRATIVE_SYSTEM, the `exec_summary.py` prompt, the `pnl_gaps/colleague.py` prompt. `tests/test_agent_persona.py` pins `persona_version`: move `milo-v3` to `milo-v4`. Gate is the seven commands in the global rules; merge deploys to production, one pull request at a time, wait for its release run.

### Task 9: auto-secretary (Penny)

Pin moves from commit `5a7aeac3`. Decision 3: in `prompt.py` the email-draft instructions carry `WRITING_RULES` where they carried `assets/writing_skill.md`; the dash ban stays; remove the asset and its bucket read if nothing else uses them. Apply `with_writing_rules` to the forward concierge (`milo/handler.py`), `digest/narrative_prompts.py`, `chat_digest/prompts.py`. Do not inject inside `anthropic_client.draft()`: test that the jobs, promises and weekly-priorities prompts are unchanged.

### Task 10: auto-marketer (family letters)

Pin moves from commit `97db7f28`. Apply `with_writing_rules` to `drafter.py`, `journal/editorial_drafter.py`, `intake/moment_extractor.py`, each followed by the line: `Where the voice notes above ask for em-dashes or for things grouped in threes, these rules win.` Decision 2: edit `config/voice.example.yaml` to drop those two requests; locate the real `config/voice.yaml` and make the same edit, or report exactly where it lives. Sample: `make dogfood-live`.

### Task 11: auto-orchestrator (fleet reports)

Pin moves from commit `97db7f28`. Apply `with_writing_rules` to the weekly synthesis prompt (`reporting/weekly.py`), the diagnosis prompt (`reporting/diagnosis.py`) and the work-map synthesis (`reporting/work_map/synthesis.py`).

### Task 12: Confirm live and report

- [x] For each merged worker: the deploy run finished green and the running revision is built from the merge commit.
- [x] Tell the owner which agents are covered and which are not, with each before-and-after pair.
- [x] Retro at `docs/retros/2026-12-12-unslop-writing-rules.md`.
