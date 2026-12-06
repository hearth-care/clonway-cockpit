# One colleague experience

Every colleague (Milo, Maud, Penny, Gareth, Red House Admissions) should feel the same in a Google
Chat direct message. Only three things differ: the soul (what the colleague knows and how it
sounds), its memory, and the read tools it can call. The conversation itself is shared code, so a
worker no longer hand-rolls its own and the workers cannot drift apart.

Three modules provide it:

- `clonway_cockpit.colleague_engine` runs one model turn with read tools (`ColleagueTool`,
  `ToolBox`, `run_turn`).
- `clonway_cockpit.colleague_chat` is the Chat conversation (`ColleagueChat`, `Accepted`,
  `is_free_text_dm`). It builds on [live replies](live-replies.md) and
  [thread memory](thread-memory.md).
- `clonway_cockpit.colleague_conformance` is the check a worker's tests run.

## The contract

Operator means an email on the worker's allowlist (`CLONWAY_CHAT_OPERATORS`). In a direct message:

1. The immediate reply to Chat is exactly `{}`, so Chat shows no second message of its own.
2. One message is created per question. It starts as `DEFAULT_PLACEHOLDER`, is edited in place with
   honest progress lines, and ends as the answer passed through `to_chat_text`. Nothing else is
   created in that space.
3. A second question in the same DM sends the model the first question and the first answer.
4. Chat redelivering the first event creates no new message and spends no model turn.
5. A model failure leaves that question's message reading `DEFAULT_FAILURE_TEXT`. Memory and the
   seen-store are written only after a successful answer, so a redelivery can retry.
6. A direct message from anyone who is not an operator gets `{}`, no message and no model turn.
   This is the owner-only air-gap: outsiders never reach the model.

Group spaces are not handled here in v1: `accept` answers `{}` with no work, and they stay on the
[group-chat](group-chat.md) wire. Slash commands and card clicks are also not this class's job.

## What a worker supplies

| Piece | What it is |
| --- | --- |
| `colleague` | A `Colleague` (persona plus soul). `system_prompt` composes it through the constitution. |
| `model` | A `ToolCompleter`; the `Gateway` satisfies it (`complete_tools`). |
| `tools` | A `ToolBox` of read tools, each with an honest progress line such as "Checking the rota…". |
| `transport` | A `LiveMessageTransport` over the worker's own Chat client. |
| `allowlist` | `load_allowlist()` or an explicit set of operator emails. |
| `memory` | Optional. A function from space id to a `ThreadTranscript`-like object (`recent()` or `context()`, and `record(role, text)`). Roles are `"user"` and `"persona"`. |
| `seen` | Optional. Anything with `in` and `add`, ideally durable, so redelivery is a no-op. |

Tools are read tools. A tool that changes anything must not be a `ColleagueTool`: writes keep going
through the worker's existing approval card and write gate. There is no second write path. A tool
that raises costs the turn nothing: the model is told "That didn't work: <ExceptionTypeName>." and
only the exception type is logged.

## Mounting it

```python
chat = ColleagueChat(colleague=colleague, model=gateway, role="chat", tools=toolbox,
                     transport=rest_transport, allowlist=load_allowlist(),
                     memory=lambda space: ThreadTranscript(base, handle, scope_for_space(space)),
                     seen=seen_store, greeting="Hello, I'm Vera.")

@app.post("/chat")
async def chat_endpoint(request: Request, background: BackgroundTasks):
    event = await request.json()
    if routed := handle_slash_or_card(event):      # the worker's own commands and cards first
        return routed
    accepted = chat.accept(event)                  # never raises
    if accepted.work:
        background.add_task(accepted.work)         # your own background mechanism
    return accepted.response
```

`accept` takes the add-on and the classic event shapes alike. `is_free_text_dm(event)` is the helper
for routing: a MESSAGE in a DM with text and no slash command. The greeting on `ADDED_TO_SPACE` is
posted through the REST transport, not the synchronous body, so it is identical for both app kinds.
The background runner should log a failed turn and carry on; `work` re-raises after posting the
failure text so that a retry is possible.

## Running the check

```python
from clonway_cockpit.colleague_conformance import (
    ScriptedModel, assert_colleague_experience, harness_for)

def test_experience():
    model, transport = ScriptedModel(), FakeChatTransport()
    chat = build_chat(model=model, transport=transport)   # your real wiring, fakes at the edges
    assert_colleague_experience(harness_for(chat, model, transport),
        operator_email="boss@example.com", outsider_email="stranger@example.com", shape="addon")
```

Run it for `shape="classic"` as well. A worker that mounts its own wire implements the
`ExperienceHarness` protocol instead (`send`, `transport`, `script_answer`, `script_failure`,
`model_inputs`); `dm_event` and `added_event` build the events. Each failure says in plain English
which of the six parts broke.

## What stays per worker

Approval cards and the write gate, slash commands, card clicks, the soul, the choice of tools, and
the durable stores behind memory and `seen`.
