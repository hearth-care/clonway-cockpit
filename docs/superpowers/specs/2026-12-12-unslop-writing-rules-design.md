# Unslop writing rules for every fleet agent: design

Date: 12 December 2026. Owner: the business owner. Tracking home: the draft pull request on
`hearth-care/clonway-cockpit` that carries this file.

## Intent

The owner asked on 12 December 2026 that every Clonway agent, Gareth included, "install and employ
the Unslop skill when drafting prose of any kind be that messages in Gchat or email drafts".
Unslop is the open-source writing-cleanup skill at <https://github.com/theclaymethod/unslop>.

The agents are deployed Python services. They never read a skill folder, so "install and employ"
means two things here: the rules are written into the instructions each agent sends to the model
whenever it writes for a person, and Unslop's own scanner is used to check what the agents
write when they are tested.

The design and five questions were put to the owner in a Claude doc
(<https://claude.ai/artifact/XZJAormN6xNA3Dk9tbZYT4>). Their answers, read back from the doc at
14:04 on 12 December 2026, are recorded under Decisions and settle the design.

## What Unslop is, and what is taken from it

Read at commit `0f4a07f5ca8bb400b4d4450b00d67c6e4a30b85a` (version 2.3.0, pushed 14 November
2026). Its README and its skill file both state the licence as MIT. The repository has no
licence file and no copyright line.

Taken:

- The catalogue of machine-writing habits and the fact-protection rules, restated in our own
  words as one block of about 300 words (`WRITING_RULES`).
- Two of its scanner scripts, copied in: `banned_phrase_scan.py` (flagged phrases and sentence
  patterns) and `structure_scan.py` (rhythm, repeated openers, tacked-on "-ing" endings, recap
  endings), with the two helper modules they import, `_lang.py` and `readability_metrics.py`.
  All four are standard-library pattern matching. Each was read line by line before copying;
  none opens a network connection, starts a process or reads any file other than the text it is
  asked to scan.

Left out on purpose:

- Its personality guide (opinions, anecdotes, "some mess"), its advice to drop hedges, and its
  warning against "never" and "all". Our agents must not invent an opinion and use "never" for
  real rules.
- The third scanner, `silhouette_scan.py`. It scores the outline of long essays against a
  reference data file kept in Unslop's test fixtures, and needs three or more paragraphs of
  running prose; it adds little for chat replies and short emails.
- "Teach" and "mimic" (reads a person's chat transcripts), "contribute" (opens pull requests on
  Unslop), the test bench that calls other model providers, and every installer line.
- Any live rewriting pass. Unslop's own benchmark records its latest independent result for
  automatic rewriting as "no-ship".

## Decisions (the owner's answers)

1. **How far to go: C.** The rules go into every agent's instructions, and Unslop's own scanner
   scripts are copied into the framework to count flagged habits when each agent is tested.
   No live second pass.
2. **Family letters: B.** Unslop wins over the marketer's voice file. The example voice file
   loses its requests for em-dashes and groups of three, and the real voice file gets the same
   edit.
3. **Secretary email drafts: C.** The text of the owner's "writing" skill in the drafting
   instructions is replaced by the Unslop block.
4. **Edge of "all our agents": A.** Eight workers, listed under Coverage. The drive librarian's
   rename reasons and the phone system's call summaries stay out.
5. **Merging the inspector's change: A.** Approved in advance: merge once its tests pass and its
   before-and-after sample is in the pull request.

## Goals

- Every piece of prose a model writes for a person, in the eight workers, is written under
  `WRITING_RULES`.
- One copy of the rules, held in this framework. Workers import it; none carries its own copy.
- A before-and-after sample per agent from a real-model run on made-up data, scored with the
  copied scanner, recorded in that worker's pull request.

## Non-goals

- No change to wording fixed in code (Gareth's follow-up email, HR's emails and cards).
- No change to prompts whose answer is data fields with no sentences.
- No live checking or rewriting of messages.

## Anti-goals

- A fact changed for style. The block says facts outrank every rule in it.
- An agent that loses its own tone. Gareth's supplier emails stay casual and end "Cheers".
- A style rule placed where it could outrank the five mandatory safety rules.

## Design

### 1. The rules block (`clonway_cockpit.writing_rules`)

`WRITING_RULES` holds the block exactly as shown to the owner in the doc, which they left unedited.
`with_writing_rules(prompt)` returns the prompt with the block appended after a separator, for
instructions built outside the shared composer.

### 2. The composer

`compose_system_prompt(soul, *, constitution=..., writing_rules=WRITING_RULES)` now builds
character, then the writing rules, then the mandatory safety rules. The safety rules stay last
so nothing outranks them. `writing_rules=None` leaves the block out, for a caller whose answer
is not prose. Every worker that composes through this function gets the rules by taking the
release; no worker code changes for those paths.

### 3. The scanner (`clonway_cockpit.unslop`)

`clonway_cockpit/unslop/_vendor/` holds the four copied files, changed only where they import
each other (package-relative imports in place of a `sys.path` edit). A `NOTICE.md` beside them
records the source, the commit, the stated licence, the SHA-256 of each original and the change
made. The folder is excluded from ruff and mypy so the copies stay close to the originals.

`clonway_cockpit.unslop.scan_prose(text, *, genre="prose")` is our thin front: it runs both
scanners and returns one `ProseScan` with the phrase hits, the structure flags, and plain counts
(words, em-dashes, bold spans, exclamation marks). `ProseScan.hits` is the number used in
before-and-after tables. It is a test and evaluation aid; no agent calls it when replying.

### 4. Precedence

Inside the block: the agent's own tone, greeting, sign-off and layout stand; the rules cover
what those leave open; facts outrank every rule. Two workers differ by the owner's decision:

- Marketer: the block is followed by one line saying it wins over the voice notes on
  punctuation and grouping.
- Secretary: the block replaces the "writing" skill text in the email-draft instructions. Its
  existing ban on dashes stays.

## Coverage

| Worker | Prose a model writes | How the rules arrive |
|---|---|---|
| auto-procurer (Gareth) | Chat replies; quote-request email drafts | Composer, by taking the release |
| auto-admissions (Parvine) | Chat; admission email; council care-needs response; "Who called?" answers; thank-you line; referral summaries; applicant verdict lines | Composer for chat; `with_writing_rules` on the other six |
| auto-inspector (Maud) | Care-record answers in chat; terminal readiness chat | `with_writing_rules` on the care-questions soul; composer for the terminal chat |
| auto-hr (Penny) | Chat replies (switched off in production) | Composer |
| auto-bookkeeper (Milo) | Chat; chat-digest summary; executive summary; profit-and-loss comments | `with_writing_rules` on each |
| auto-secretary (Penny) | Email reply drafts; forwarded-email drafts; digest summaries | Block replaces the writing skill in drafts; `with_writing_rules` elsewhere |
| auto-marketer (letters) | Monthly letters; journal pieces; photo captions | `with_writing_rules` plus the precedence line; voice file edited |
| auto-orchestrator (reports) | Weekly fleet report; fleet diagnosis; work map | `with_writing_rules` on each |

Out: auto-librarian, voip-monitor, intercall-bells.

## Approaches considered

- **Rules in the shared composer, scanner copied from Unslop (chosen, the owner's answer 1C).** One
  copy of the rules, no added delay per message, and the check is Unslop's own code.
- **Rules plus a checker we write.** My recommendation in the doc; avoids third-party code whose
  licence is stated but not supplied. The owner chose the Unslop scanner.
- **A live second pass that rewrites on a hit.** Adds seconds and a second model call per hit,
  and automatic rewriting is the part Unslop's benchmark has not proven safe.

## Constraints

- Workers pin a release tag of this framework. The rules reach a worker only when it takes the
  release, so this framework ships first as 0.7.0.
- auto-bookkeeper pins 0.5.1, and 0.6.0 removed the built-in fleet bucket: its bump must confirm
  `CLONWAY_FLEET_BUCKET` is set before merging, because its merge deploys to production.
- auto-marketer, auto-orchestrator and auto-secretary pin raw commits older than 0.6.0; each
  bump carries a framework delta that its own test suite must clear.
- auto-procurer: drafts only, never rewrite an existing draft, no real supplier names in tests.
- Each worker merges through its own gate, one at a time where a merge deploys.

## Left to the builder

- The exact line in each worker where `with_writing_rules` is applied, from the inventory in
  the plan.
- How each worker produces its real-model sample on made-up data.
