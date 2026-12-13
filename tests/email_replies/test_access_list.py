"""The group that is the list of who an agent answers by email."""

from __future__ import annotations

import sys
import types
from collections.abc import Mapping
from typing import Any

import pytest

from clonway_cockpit.email_replies import access_list
from clonway_cockpit.email_replies.access_list import AccessListUnavailable, members

LOOKUP = "https://cloudidentity.googleapis.com/v1/groups:lookup"
MEMBERSHIPS = "https://cloudidentity.googleapis.com/v1/groups/abc123/memberships"
GROUP = "access@example.test"


def _m(address: str, kind: str = "USER") -> dict[str, Any]:
    return {"preferredMemberKey": {"id": address}, "type": kind}


class _Api:
    def __init__(self, pages: list[Any], lookup: dict[str, Any] | None = None) -> None:
        self.pages = pages
        self.lookup = {"name": "groups/abc123"} if lookup is None else lookup
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, params: Mapping[str, str]) -> Mapping[str, Any]:
        self.calls.append((url, dict(params)))
        if url == LOOKUP:
            return self.lookup
        assert url == MEMBERSHIPS
        # Without view=FULL the API leaves out each membership's type, so every one is skipped.
        assert params["view"] == "FULL"
        token = params.get("pageToken")
        page: Mapping[str, Any] = self.pages[int(token) if token else 0]
        return page


def test_members_looks_the_group_up_then_reads_its_memberships() -> None:
    api = _Api([{"memberships": [_m("Owner@Example.test"), _m("b@example.test")]}])

    assert members(GROUP, get=api) == frozenset({"owner@example.test", "b@example.test"})
    assert api.calls[0] == (LOOKUP, {"groupKey.id": GROUP})
    assert api.calls[1] == (MEMBERSHIPS, {"pageSize": "200", "view": "FULL"})


def test_members_joins_pages() -> None:
    api = _Api(
        [
            {"memberships": [_m("a@example.test")], "nextPageToken": "1"},
            {"memberships": [_m("b@example.test")]},
        ]
    )

    assert members(GROUP, get=api) == frozenset({"a@example.test", "b@example.test"})
    assert api.calls[2][1] == {"pageSize": "200", "view": "FULL", "pageToken": "1"}


def test_groups_and_service_accounts_are_never_senders() -> None:
    api = _Api(
        [
            {
                "memberships": [
                    _m("a@example.test"),
                    _m("team@example.test", "GROUP"),
                    _m("robot@example.test", "SERVICE_ACCOUNT"),
                ]
            }
        ]
    )

    assert members(GROUP, get=api) == frozenset({"a@example.test"})


@pytest.mark.parametrize(
    "odd",
    [
        {"preferredMemberKey": {"id": "untyped@example.test"}},
        {"type": "USER"},
        {"type": "USER", "preferredMemberKey": {}},
        {"type": "USER", "preferredMemberKey": {"id": "   "}},
        "not a membership",
    ],
    ids=["no-type", "no-key", "no-address", "blank-address", "not-an-object"],
)
def test_a_membership_of_an_unexpected_shape_makes_the_whole_list_unavailable(odd: Any) -> None:
    # Fail closed: leaving one odd membership out would still answer the others from a list
    # nobody can vouch for.
    with pytest.raises(AccessListUnavailable):
        members(GROUP, get=_Api([{"memberships": [_m("a@example.test"), odd]}]))


def test_a_page_that_is_not_a_mapping_is_unavailable() -> None:
    with pytest.raises(AccessListUnavailable):
        members(GROUP, get=_Api(["not a page"]))


def test_an_empty_group_is_a_readable_empty_list() -> None:
    assert members(GROUP, get=_Api([{}])) == frozenset()


def test_a_later_page_without_memberships_is_unavailable_not_a_shorter_list() -> None:
    api = _Api([{"memberships": [_m("a@example.test")], "nextPageToken": "1"}, {}])

    with pytest.raises(AccessListUnavailable):
        members(GROUP, get=api)


def test_a_first_page_without_memberships_but_with_more_pages_is_unavailable() -> None:
    api = _Api([{"nextPageToken": "1"}, {"memberships": [_m("a@example.test")]}])

    with pytest.raises(AccessListUnavailable):
        members(GROUP, get=api)


def test_memberships_that_are_not_a_list_are_unavailable() -> None:
    with pytest.raises(AccessListUnavailable):
        members(GROUP, get=_Api([{"memberships": {"a": _m("a@example.test")}}]))


def _failing(url_part: str) -> Any:
    api = _Api([{"memberships": [_m("a@example.test")]}])

    def get(url: str, params: Mapping[str, str]) -> Mapping[str, Any]:
        if url_part in url:
            raise RuntimeError("403 for a@example.test")
        return api(url, params)

    return get


@pytest.mark.parametrize("failing_call", ["groups:lookup", "memberships"])
def test_an_http_error_on_either_call_is_unavailable(failing_call: str) -> None:
    with pytest.raises(AccessListUnavailable):
        members(GROUP, get=_failing(failing_call))


def test_a_lookup_without_a_name_is_unavailable() -> None:
    with pytest.raises(AccessListUnavailable):
        members(GROUP, get=_Api([{}], lookup={}))


def test_ten_pages_are_read_and_an_eleventh_is_unavailable() -> None:
    def pages(count: int) -> list[dict[str, Any]]:
        return [
            {"memberships": [_m(f"p{i}@example.test")], "nextPageToken": str(i + 1)}
            if i < count - 1
            else {"memberships": [_m(f"p{i}@example.test")]}
            for i in range(count)
        ]

    assert len(members(GROUP, get=_Api(pages(10)))) == 10
    with pytest.raises(AccessListUnavailable):
        members(GROUP, get=_Api(pages(11)))


# --- live_get ---------------------------------------------------------------------------------


class _Response:
    def __init__(self, body: Any) -> None:
        self._body = body

    def raise_for_status(self) -> None:
        pass

    def json(self) -> Any:
        return self._body


class _Session:
    made: list[_Session] = []

    def __init__(self, credentials: Any) -> None:
        self.credentials = credentials
        self.calls: list[dict[str, Any]] = []
        type(self).made.append(self)

    def get(self, url: str, **kwargs: Any) -> _Response:
        self.calls.append({"url": url, **kwargs})
        return _Response({"name": "groups/abc123"})


def _fake_google(monkeypatch: pytest.MonkeyPatch, credentials: Any) -> list[list[str]]:
    scopes_asked: list[list[str]] = []

    def default(*, scopes: list[str]) -> tuple[Any, str]:
        scopes_asked.append(scopes)
        return credentials, "project"

    # Stand-in modules, so these tests neither need nor touch the real Google library: CI
    # installs without the google extra.
    google = types.ModuleType("google")
    auth = types.ModuleType("google.auth")
    transport = types.ModuleType("google.auth.transport")
    requests = types.ModuleType("google.auth.transport.requests")
    auth.default = default  # type: ignore[attr-defined]
    requests.AuthorizedSession = _Session  # type: ignore[attr-defined]
    google.auth = auth  # type: ignore[attr-defined]
    auth.transport = transport  # type: ignore[attr-defined]
    transport.requests = requests  # type: ignore[attr-defined]
    for module in (google, auth, transport, requests):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    _Session.made = []
    return scopes_asked


def test_live_get_reads_as_the_service_account_with_the_groups_readonly_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scopes = _fake_google(monkeypatch, types.SimpleNamespace(quota_project_id=None))

    get = access_list.live_get()
    assert get(LOOKUP, {"groupKey.id": GROUP}) == {"name": "groups/abc123"}

    assert scopes == [["https://www.googleapis.com/auth/cloud-identity.groups.readonly"]]
    (call,) = _Session.made[0].calls
    assert call["url"] == LOOKUP
    assert call["params"] == {"groupKey.id": GROUP}
    assert "x-goog-user-project" not in call["headers"]
    assert call["timeout"] == 10.0


def test_live_get_names_the_quota_project_when_the_credentials_have_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_google(monkeypatch, types.SimpleNamespace(quota_project_id="quota-project"))

    access_list.live_get()(LOOKUP, {"groupKey.id": GROUP})

    (call,) = _Session.made[0].calls
    assert call["headers"]["x-goog-user-project"] == "quota-project"


def test_the_module_does_not_import_google_or_httpx_at_load() -> None:
    source = access_list.__loader__.get_source(access_list.__name__)  # type: ignore[union-attr]
    assert source is not None
    top_level = [line for line in source.splitlines() if line.startswith(("import ", "from "))]
    assert not any("google" in line or "httpx" in line for line in top_level)
    assert "httpx" not in source
