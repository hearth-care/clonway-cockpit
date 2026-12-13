from __future__ import annotations

import pytest

from clonway_cockpit.email_replies.gate import Inbound, judge

MAILBOX = "agent@example.test"
SENDER = "owner@example.test"
ALLOWED = frozenset({SENDER})
TAGGED = "agent+daily.20261213.0123456789abcdef@example.test"
PASS = (
    "mx.google.com; dkim=pass header.i=@example.test; dmarc=pass (p=NONE) header.from=example.test"
)


def _msg(
    *,
    from_addr: str = SENDER,
    to: tuple[str, ...] = (MAILBOX,),
    headers: dict[str, tuple[str, ...]] | None = None,
) -> Inbound:
    base: dict[str, tuple[str, ...]] = {"authentication-results": (PASS,)}
    base.update(headers or {})
    return Inbound(message_id="m1", thread_id="t1", from_addr=from_addr, to=to, headers=base)


def _judge(msg: Inbound, *, answered_today: int = 0):
    return judge(msg, allowed=ALLOWED, mailbox=MAILBOX, answered_today=answered_today)


def test_a_good_reply_to_the_plain_address_is_ok_and_carries_the_sender() -> None:
    verdict = _judge(_msg())
    assert verdict.reason == "ok"
    assert verdict.sender == SENDER


def test_an_address_with_a_plus_suffix_is_the_agents_own() -> None:
    assert _judge(_msg(to=(TAGGED,))).reason == "ok"
    assert _judge(_msg(to=("agent+anything@example.test",))).reason == "ok"


def test_the_address_is_matched_without_regard_to_case_and_display_name() -> None:
    assert _judge(_msg(to=(MAILBOX.upper(),))).reason == "ok"
    assert _judge(_msg(to=(f"Agent <{MAILBOX}>",))).reason == "ok"


def test_the_address_may_be_any_recipient() -> None:
    assert _judge(_msg(to=("someone@example.test", MAILBOX))).reason == "ok"


def test_agent_only_on_the_cc_line_is_not_addressed() -> None:
    msg = _msg(to=("someone@example.test",), headers={"cc": (MAILBOX,)})
    verdict = _judge(msg)
    assert verdict.reason == "not_addressed"


@pytest.mark.parametrize(
    "to",
    [("someone@example.test",), ("agent@elsewhere.test",), ("agent.garth@example.test",), ()],
)
def test_mail_to_another_address_is_not_addressed(to: tuple[str, ...]) -> None:
    assert _judge(_msg(to=to)).reason == "not_addressed"


def test_a_sender_header_naming_another_address_is_refused_as_on_behalf() -> None:
    msg = _msg(headers={"sender": ("calendar@example.test",)})
    verdict = _judge(msg)
    assert verdict.reason == "on_behalf"
    assert verdict.sender == SENDER


def test_a_sender_header_equal_to_from_is_fine() -> None:
    assert _judge(_msg(headers={"sender": (f"Ada Marsh <{SENDER.upper()}>",)})).reason == "ok"


def test_a_sender_who_is_not_allowed_is_refused() -> None:
    verdict = _judge(_msg(from_addr="stranger@example.test"))
    assert verdict.reason == "not_allowed"
    assert verdict.sender == "stranger@example.test"


def test_an_unparseable_from_is_not_allowed() -> None:
    assert _judge(_msg(from_addr="")).reason == "not_allowed"
    assert _judge(_msg(from_addr=f"{SENDER}, stranger@example.test")).reason == "not_allowed"


def test_the_agent_itself_is_refused_even_if_listed_as_allowed() -> None:
    msg = _msg(from_addr=MAILBOX.upper())
    verdict = judge(
        msg,
        allowed=frozenset({SENDER, MAILBOX}),
        mailbox=MAILBOX,
        answered_today=0,
    )
    assert verdict.reason == "from_self"


def test_from_with_a_display_name_is_parsed_and_lower_cased() -> None:
    verdict = _judge(_msg(from_addr='"Ada Marsh" <OWNER@Example.Test>'))
    assert verdict.reason == "ok"
    assert verdict.sender == SENDER


def test_missing_authentication_results_is_refused() -> None:
    msg = Inbound("m1", "t1", SENDER, (MAILBOX,), headers={})
    assert _judge(msg).reason == "not_authenticated"


def test_dmarc_fail_is_refused() -> None:
    failing = "mx.google.com; dmarc=fail (p=NONE) header.from=example.test"
    assert (
        _judge(_msg(headers={"authentication-results": (failing,)})).reason == "not_authenticated"
    )


def test_header_from_a_different_domain_is_refused() -> None:
    other = "mx.google.com; dmarc=pass (p=NONE) header.from=attacker.test"
    assert _judge(_msg(headers={"authentication-results": (other,)})).reason == "not_authenticated"


def test_dkim_pass_without_dmarc_is_refused() -> None:
    only_dkim = "mx.google.com; dkim=pass header.i=@example.test"
    assert (
        _judge(_msg(headers={"authentication-results": (only_dkim,)})).reason == "not_authenticated"
    )


def test_a_forged_header_from_another_server_cannot_vouch_for_the_message() -> None:
    real_fail = "mx.google.com; dmarc=fail (p=NONE) header.from=example.test"
    forged = "evil.test; dmarc=pass header.from=example.test"
    for order in ((real_fail, forged), (forged, real_fail)):
        verdict = _judge(_msg(headers={"authentication-results": order}))
        assert verdict.reason == "not_authenticated"


def test_an_authserv_id_that_only_starts_with_mx_google_com_is_not_trusted() -> None:
    lookalike = "mx.google.com.evil.test; dmarc=pass header.from=example.test"
    assert (
        _judge(_msg(headers={"authentication-results": (lookalike,)})).reason == "not_authenticated"
    )


def test_a_forged_pass_below_googles_own_failure_is_refused_even_if_also_named_google() -> None:
    real_fail = "mx.google.com; dmarc=fail header.from=example.test"
    below = "mx.google.com; dmarc=pass header.from=example.test"
    assert (
        _judge(_msg(headers={"authentication-results": (real_fail, below)})).reason
        == "not_authenticated"
    )


@pytest.mark.parametrize(
    "headers",
    [
        {"auto-submitted": ("auto-replied",)},
        {"auto-submitted": ("auto-generated",)},
        {"auto-submitted": ("no", "auto-replied")},
        {"precedence": ("auto_reply",)},
        {"precedence": ("bulk",)},
        {"precedence": ("Bulk",)},
    ],
)
def test_automatic_mail_is_refused(headers: dict[str, tuple[str, ...]]) -> None:
    assert _judge(_msg(headers=headers)).reason == "auto_reply"


def test_auto_submitted_no_is_a_person() -> None:
    assert _judge(_msg(headers={"auto-submitted": ("no",)})).reason == "ok"


def test_the_tenth_answer_is_allowed_and_the_eleventh_message_is_refused() -> None:
    assert _judge(_msg(), answered_today=9).reason == "ok"
    assert _judge(_msg(), answered_today=10).reason == "too_many"


def test_each_reason_is_decided_before_a_later_one() -> None:
    # A message that fails everything is reported by the first check it fails.
    msg = _msg(
        from_addr="stranger@example.test",
        to=("someone@example.test",),
        headers={"auto-submitted": ("auto-replied",), "authentication-results": ()},
    )
    assert _judge(msg, answered_today=50).reason == "not_addressed"


def test_the_checks_after_addressing_run_in_their_stated_order() -> None:
    base = {"sender": ("calendar@example.test",), "auto-submitted": ("auto-replied",)}
    from_self = _msg(from_addr=MAILBOX, headers={**base, "authentication-results": ()})
    assert _judge(from_self, answered_today=50).reason == "from_self"
    stranger = _msg(
        from_addr="stranger@example.test", headers={**base, "authentication-results": ()}
    )
    assert _judge(stranger, answered_today=50).reason == "not_allowed"
    unauthenticated = _msg(headers={**base, "authentication-results": ()})
    assert _judge(unauthenticated, answered_today=50).reason == "not_authenticated"
    assert _judge(_msg(headers=base), answered_today=50).reason == "on_behalf"
    assert (
        _judge(_msg(headers={"auto-submitted": ("auto-replied",)}), answered_today=50).reason
        == "auto_reply"
    )


def _auth(value: str):
    return _judge(_msg(headers={"authentication-results": (value,)}))


GOOGLES_REAL_FORM = "mx.google.com; dmarc=pass (p=NONE sp=NONE dis=NONE) header.from=example.test"


def test_googles_real_form_with_the_comment_between_passes() -> None:
    assert _auth(GOOGLES_REAL_FORM).reason == "ok"


def test_a_full_google_header_with_other_methods_passes() -> None:
    value = (
        "mx.google.com; dkim=pass header.i=@example.test header.s=s1 header.b=abc; "
        "spf=pass (google.com: domain of owner@example.test designates 1.2.3.4 as permitted "
        "sender) smtp.mailfrom=owner@example.test; "
        "dmarc=pass (p=NONE sp=NONE dis=NONE) header.from=example.test"
    )
    assert _auth(value).reason == "ok"


def test_dmarc_pass_inside_an_arc_comment_beside_a_dmarc_fail_is_refused() -> None:
    value = (
        "mx.google.com; arc=pass (i=1 spf=pass spfdomain=attacker.test dkim=pass "
        "dkdomain=attacker.test dmarc=pass fromdomain=example.test); "
        "spf=pass smtp.mailfrom=x@attacker.test; "
        "dmarc=fail (p=NONE sp=NONE dis=NONE) header.from=example.test"
    )
    assert _auth(value).reason == "not_authenticated"


def test_dmarc_pass_inside_an_spf_comment_beside_a_dmarc_fail_is_refused() -> None:
    value = (
        "mx.google.com; spf=pass (google.com: dmarc=pass header.from=example.test) "
        "smtp.mailfrom=x@attacker.test; dmarc=fail header.from=example.test"
    )
    assert _auth(value).reason == "not_authenticated"


def test_dmarc_pass_inside_a_quoted_envelope_sender_is_refused() -> None:
    value = (
        'mx.google.com; spf=pass smtp.mailfrom="a dmarc=pass b"@attacker.test; '
        "dmarc=fail header.from=example.test"
    )
    assert _auth(value).reason == "not_authenticated"


def test_dmarc_pass_only_inside_a_nested_comment_is_refused() -> None:
    value = "mx.google.com; spf=pass (outer (inner dmarc=pass header.from=example.test) more)"
    assert _auth(value).reason == "not_authenticated"


def test_an_unclosed_comment_or_quote_is_refused() -> None:
    assert _auth("mx.google.com; dmarc=pass (p=NONE header.from=example.test").reason == (
        "not_authenticated"
    )
    assert _auth('mx.google.com; dmarc=pass header.from="example.test').reason == (
        "not_authenticated"
    )


def test_two_dmarc_clauses_are_refused_even_when_both_pass() -> None:
    value = (
        "mx.google.com; dmarc=pass header.from=example.test; dmarc=pass header.from=example.test"
    )
    assert _auth(value).reason == "not_authenticated"


def test_two_dmarc_clauses_one_failing_are_refused() -> None:
    value = (
        "mx.google.com; dmarc=pass header.from=example.test; dmarc=fail header.from=example.test"
    )
    assert _auth(value).reason == "not_authenticated"


@pytest.mark.parametrize(
    "domain", ["notexample.test", "example.test.evil.test", "mail.example.test", "xexample.testx"]
)
def test_header_from_that_merely_contains_the_senders_domain_is_refused(domain: str) -> None:
    assert _auth(f"mx.google.com; dmarc=pass header.from={domain}").reason == "not_authenticated"


def test_header_from_is_compared_without_regard_to_case() -> None:
    assert _auth("mx.google.com; dmarc=pass header.from=EXAMPLE.test").reason == "ok"


@pytest.mark.parametrize("result", ["passx", "softpass", "neutral", "none", "temperror"])
def test_only_the_exact_result_pass_counts(result: str) -> None:
    assert _auth(f"mx.google.com; dmarc={result} header.from=example.test").reason == (
        "not_authenticated"
    )


def test_a_dmarc_clause_without_header_from_is_refused() -> None:
    assert _auth("mx.google.com; dmarc=pass (p=NONE)").reason == "not_authenticated"


def test_header_from_in_another_clause_does_not_count_for_dmarc() -> None:
    value = "mx.google.com; dkim=pass header.from=example.test; dmarc=pass (p=NONE)"
    assert _auth(value).reason == "not_authenticated"


def test_two_from_headers_are_refused() -> None:
    verdict = _judge(_msg(headers={"from": (SENDER, "stranger@example.test")}))
    assert verdict.reason == "not_allowed"


def test_one_from_header_is_fine() -> None:
    assert _judge(_msg(headers={"from": (SENDER,)})).reason == "ok"


def test_one_from_header_with_two_addresses_is_refused() -> None:
    both = f"{SENDER}, stranger@example.test"
    assert _judge(_msg(from_addr=both, headers={"from": (both,)})).reason == "not_allowed"
    assert _judge(_msg(from_addr=f"stranger@example.test, {SENDER}")).reason == "not_allowed"


def test_a_display_name_holding_an_allowed_address_does_not_make_the_sender_one() -> None:
    forged = f'"{SENDER}" <stranger@example.test>'
    verdict = _judge(_msg(from_addr=forged))
    assert verdict.reason == "not_allowed"
    assert verdict.sender == "stranger@example.test"


LIVE_SHAPE = (
    "mx.google.com; dkim=pass header.i=@example.test header.s=google header.b=AbCd1234; "
    "arc=pass (i=1); spf=pass (google.com: domain of owner@example.test designates 192.0.2.1 "
    "as permitted sender) smtp.mailfrom=owner@example.test; "
    "dmarc=pass (p=NONE sp=NONE dis=NONE) header.from=example.test; dara=fail header.i=@example.test"
)


def test_the_live_header_between_two_users_of_one_domain_passes() -> None:
    assert _auth(LIVE_SHAPE).reason == "ok"


def test_the_same_live_header_with_dmarc_fail_is_refused() -> None:
    failing = LIVE_SHAPE.replace("dmarc=pass", "dmarc=fail")
    assert failing != LIVE_SHAPE
    assert _auth(failing).reason == "not_authenticated"
