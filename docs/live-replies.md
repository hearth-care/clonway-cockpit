# Live replies

A live reply answers a Chat question with **one message**. The worker posts a placeholder, edits it
with short progress lines while the agent works, then edits it into the final plain-text answer.
Without it, the placeholder stays in the DM for ever and the answer arrives as a second bubble.

Code: `clonway_cockpit.live_reply` (the lifecycle) and `clonway_cockpit.chat_text` (Markdown to Chat
formatting). Both are stdlib-only. `ChatRouter` has an opt-in switch, and the shipped `--serve` app
turns it on (set `CLONWAY_CHAT_LIVE_REPLIES=0` to turn it off).

## The sync `{}` ack

The HTTP reply to Chat stays the empty acknowledgement (`ack_response()`, which is `{}`). The reply
is not returned in that response; it is created and edited through the Chat REST API from the
background task. This is already how `build_addon_app` works, so nothing changes at the edge.

## The LiveReply lifecycle

```python
reply = LiveReply(transport, space, key=f"{message_name}:{persona.handle}").start()
with live_progress(reply):
    text = respond(...)          # may call report_progress("Checking the ledger")
reply.finish(to_chat_text(text))
```

- `start()` creates the placeholder once, using a Chat custom `messageId` derived from `key`.
- `progress(text)` edits the message. It is best-effort: it returns `False` and does nothing when the
  reply is not started, already finished, the text is unchanged, or less than `min_interval` (1 s)
  has passed since the last write. It never raises.
- `finish(text)` waits out the remainder of `min_interval`, then edits in the answer. If Chat says
  the message is gone (404) it creates a new message with the id `key + ":final"`. Other errors
  propagate so the worker's retry machinery sees them. Calling it again re-applies the same text.
- `fail(text=DEFAULT_FAILURE_TEXT)` is `finish` that never raises. `withdraw()` deletes the
  placeholder, for a responder that decides not to reply.
- `run_live(transport, space, key=..., work=fn)` does all of the above around a function.

## Idempotent keying

Key on the inbound `message.name` (plus the persona handle if several personas can answer). Chat
returns HTTP 409 when a `messageId` already exists, and `create_text` turns that into "return the
existing name". A redelivered event therefore finds the same bubble and overwrites it. When a
responder raises, the router calls `fail()` and re-raises; the event stays un-marked, Chat
redelivers, and the retry edits the apology into the real answer. If an event arrives with no
`message.name`, the router falls back to the space plus a hash of the text, so two identical
messages in one space would share a bubble.

## Progress from tools

`report_progress(text)` sends a line to the reply that `live_progress` set for the current context.
`ToolProgress` maps tool names to labels:

```python
PROGRESS = ToolProgress({
    "xero_*": "Checking Xero",            # prefix: any tool starting xero_
    "xero_invoices_list": "Reading invoices",  # exact name wins, then longest prefix
    "send_email": None,                   # no line for this tool
}, default="Working on it…")

# in the tool loop, before running each tool:
PROGRESS.report(tool_name)
```

Keep labels honest. A label must describe only what the tool really does: "Reading invoices" for a
read-only tool is fine, "Sending the email" before an approval step is not. Progress lines are the
one place a user will believe the agent without checking.

Context variables do not cross into new threads. If the tool loop fans out to a thread pool, call
`reply.progress(...)` on the `LiveReply` object directly from the worker threads.

## Throttle

Chat limits writes per space (about one a second), so progress is dropped rather than queued. The
final `finish` always lands, because it sleeps for what remains of the interval first.

## Formatting

Chat text messages do not render Markdown. Pass the answer through `to_chat_text(markdown)`:
`**bold**` becomes `*bold*`, italics become `_x_`, headings become bold lines, bullets become `•`,
links become `<url|text>`, tables become lines of cells joined by ` · ` with a bold header, and
horizontal rules are dropped. Inline code and fenced code blocks are left untouched.

Keep cards for things that need buttons (approvals, for example). Post them as new messages after
the text has been finished; a card cannot be edited into the same bubble as plain text here.

## Failure handling

Wrap work in `run_live`, or call `fail()` yourself. The user sees the apology text in the same
bubble, and a redelivery overwrites it with the real answer.

## Known limits

- Replies still show the Chat app badge.
- No token streaming: progress is a handful of short lines, not the answer arriving word by word.
- Edited messages may show Chat's "Edited" label. [ASSUMPTION] Not yet verified on a live space.

## Adopting in a worker that has its own Chat client

Implement the three methods of `LiveMessageTransport` on your client (it is a runtime-checkable
protocol, so no base class is needed):

```python
def create_text(self, space, text, *, message_id) -> str: ...  # POST .../messages?messageId=; 409 -> existing name
def update_text(self, message_name, text) -> None: ...         # PATCH ...?updateMask=text; 404 -> MessageNotFound
def delete_message(self, message_name) -> None: ...            # DELETE; ignore 404
```

Then either set `ChatRouter(live_placeholder=DEFAULT_PLACEHOLDER)` or call `run_live` from your own
handler. `FakeChatTransport` implements the same three methods in memory and records each step in
`live_events` for tests.

See also [`colleague-chat.md`](colleague-chat.md): the shared conversation that mounts live replies for every colleague.
