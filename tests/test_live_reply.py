import threading

import pytest

from clonway_cockpit.live_reply import (
    DEFAULT_FAILURE_TEXT,
    DEFAULT_PLACEHOLDER,
    LiveMessageTransport,
    LiveReply,
    MessageNotFound,
    ToolProgress,
    live_message_id,
    live_message_name,
    live_progress,
    report_progress,
    run_live,
)


class Rec:
    def __init__(self):
        self.calls = []
        self.fail_update = None
        self.existing = set()

    def create_text(self, space, text, *, message_id):
        self.calls.append(("create", space, text, message_id))
        return f"{space}/messages/{message_id}"

    def update_text(self, message_name, text):
        self.calls.append(("update", message_name, text))
        if self.fail_update is not None:
            raise self.fail_update

    def delete_message(self, message_name):
        self.calls.append(("delete", message_name))


class Clock:
    def __init__(self):
        self.t = 100.0
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def make(tr=None, **kw):
    clock = Clock()
    tr = tr or Rec()
    r = LiveReply(tr, "spaces/A", key="k", clock=clock, sleep=clock.sleep, **kw)
    return r, tr, clock


def test_defaults_and_ids():
    assert DEFAULT_PLACEHOLDER == "…looking into it"
    assert "went wrong" in DEFAULT_FAILURE_TEXT
    mid = live_message_id("abc")
    assert mid.startswith("client-") and len(mid) <= 63 and mid == mid.lower()
    assert live_message_name("spaces/A", "abc") == f"spaces/A/messages/{mid}"
    assert isinstance(Rec(), LiveMessageTransport)


def test_start_creates_once_and_name():
    r, tr, _ = make()
    assert r.start() is r
    assert tr.calls == [("create", "spaces/A", DEFAULT_PLACEHOLDER, live_message_id("k"))]
    assert r.name == live_message_name("spaces/A", "k")


def test_progress_throttle_and_dedupe():
    r, tr, clock = make()
    assert r.progress("x") is False  # not started
    r.start()
    assert r.progress("x") is False  # too soon
    clock.t += 1.0
    assert r.progress("x") is True
    clock.t += 1.0
    assert r.progress("x") is False  # same text
    assert r.progress("y") is True
    assert [c[0] for c in tr.calls] == ["create", "update", "update"]


def test_progress_never_raises():
    tr = Rec()
    r, _, clock = make(tr)
    r.start()
    clock.t += 5
    tr.fail_update = RuntimeError("secret content")
    assert r.progress("x") is False


def test_finish_sleeps_then_updates_and_blocks_progress():
    r, tr, clock = make()
    r.start()
    clock.t += 0.4
    name = r.finish("done")
    assert clock.slept == [pytest.approx(0.6)]
    assert tr.calls[-1] == ("update", name, "done")
    clock.t += 5
    assert r.progress("late") is False
    r.finish("done")  # replay ok
    assert tr.calls[-1] == ("update", name, "done")


def test_finish_falls_back_when_not_found():
    tr = Rec()
    r, _, clock = make(tr)
    r.start()
    clock.t += 5
    tr.fail_update = MessageNotFound()
    name = r.finish("ans")
    assert tr.calls[-1] == ("create", "spaces/A", "ans", live_message_id("k:final"))
    assert name.endswith(live_message_id("k:final"))


def test_finish_other_errors_propagate():
    tr = Rec()
    r, _, clock = make(tr)
    r.start()
    clock.t += 5
    tr.fail_update = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        r.finish("ans")


def test_finish_without_start_edits_an_existing_placeholder():
    # A replay after a restart: the placeholder an earlier attempt created is edited, not left.
    r, tr, _ = make()
    r.finish("ans")
    assert tr.calls == [("update", f"spaces/A/messages/{live_message_id('k')}", "ans")]


def test_finish_without_start_creates_when_no_placeholder_exists():
    tr = Rec()
    tr.fail_update = MessageNotFound("gone")
    r, _, _ = make(tr)
    r.finish("ans")
    assert tr.calls[-1] == ("create", "spaces/A", "ans", live_message_id("k"))


def test_fail_and_withdraw_never_raise():
    tr = Rec()
    r, _, clock = make(tr)
    r.start()
    clock.t += 5
    tr.fail_update = RuntimeError("x")
    r.fail()
    tr.fail_update = None
    r.fail("custom")
    assert tr.calls[-1][2] == "custom"

    def boom(name):
        raise RuntimeError("d")

    tr.delete_message = boom
    r.withdraw()


def test_withdraw_deletes():
    r, tr, _ = make()
    r.start()
    r.withdraw()
    assert tr.calls[-1] == ("delete", r.name)


def test_context_progress():
    r, tr, clock = make()
    r.start()
    assert report_progress("x") is False
    clock.t += 2
    with live_progress(r):
        assert report_progress("Checking Xero") is True
    assert report_progress("again") is False
    assert tr.calls[-1] == ("update", r.name, "Checking Xero")


def test_context_not_in_new_thread():
    r, _, clock = make()
    r.start()
    clock.t += 2
    out = []
    with live_progress(r):
        t = threading.Thread(target=lambda: out.append(report_progress("x")))
        t.start()
        t.join()
    assert out == [False]


def test_tool_progress_labels():
    tp = ToolProgress(
        {"xero_*": "Checking Xero", "xero_invoices_*": "Reading invoices", "ping": "Pinging"}
    )
    assert tp.label("ping") == "Pinging"
    assert tp.label("xero_bills") == "Checking Xero"
    assert tp.label("xero_invoices_list") == "Reading invoices"
    assert tp.label("other") == "Working on it…"
    assert ToolProgress({}, default=None).label("x") is None
    r, tr, clock = make()
    r.start()
    clock.t += 2
    with live_progress(r):
        assert tp.report("ping") is True
        assert ToolProgress({}, default=None).report("x") is False


def test_run_live_success_and_failure(monkeypatch):
    tr = Rec()
    monkeypatch.setattr("time.sleep", lambda s: None)
    out = run_live(tr, "spaces/A", key="k", work=lambda: "hi", min_interval=0)
    assert out == "hi"
    assert tr.calls[0][0] == "create" and tr.calls[-1][2] == "hi"

    tr2 = Rec()

    def bad():
        raise ValueError("x")

    with pytest.raises(ValueError):
        run_live(tr2, "spaces/A", key="k", work=bad, min_interval=0)
    assert tr2.calls[-1][2] == DEFAULT_FAILURE_TEXT


CARD = {"cardId": "f", "card": {"sections": []}}


class CardRec(Rec):
    def update_with_card(self, message_name, text, card):
        self.calls.append(("update_with_card", message_name, text, card))
        if self.fail_update is not None:
            err, self.fail_update = self.fail_update, None  # gone once; the new message is fine
            raise err


def test_finish_with_card_uses_update_with_card():
    tr = CardRec()
    r, _, clock = make(tr)
    r.start()
    clock.t += 5
    name = r.finish("Two free.", card=CARD)
    assert tr.calls[-1] == ("update_with_card", name, "Two free.", CARD)


def test_finish_with_card_on_text_only_transport_sends_text():
    tr = Rec()
    r, _, clock = make(tr)
    r.start()
    clock.t += 5
    name = r.finish("Two free.", card=CARD)
    assert tr.calls[-1] == ("update", name, "Two free.")


def test_finish_with_card_when_message_gone_creates_text_then_applies_card():
    tr = CardRec()
    r, _, clock = make(tr)
    r.start()
    clock.t += 5
    tr.fail_update = MessageNotFound()
    name = r.finish("Two free.", card=CARD)
    final = live_message_id("k:final")
    assert tr.calls[-2] == ("create", "spaces/A", "Two free.", final)
    assert name.endswith(final)
    assert tr.calls[-1] == ("update_with_card", name, "Two free.", CARD)
