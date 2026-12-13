"""The Google group that is the list of who an agent answers by email.

An agent with an email address answers a sender only if that sender belongs to one group, so the
list is changed in Workspace by an administrator and never in a deploy. Reading it uses the
runtime service account's own credentials (it needs the "Groups Reader" admin role), with no
delegation and no impersonated person. A list that cannot be read in full, or that comes back in
a shape this module does not expect, is an error, never a shorter list: answering from half a
list could answer the wrong people.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

_API = "https://cloudidentity.googleapis.com/v1"
_SCOPE = "https://www.googleapis.com/auth/cloud-identity.groups.readonly"
_PAGE_SIZE = "200"
_MAX_PAGES = 10
_TIMEOUT_SECONDS = 10.0
# Memberships that are not people who send mail. Any other type is unexpected.
_NOT_SENDERS = frozenset({"GROUP", "SERVICE_ACCOUNT", "SHARED_DRIVE", "CBCM_BROWSER", "OTHER"})

Get = Callable[[str, Mapping[str, str]], Mapping[str, Any]]


class AccessListUnavailable(Exception):
    """The group could not be read in full."""


def _address(membership: object) -> str | None:
    """The member's address when it is a person, None when it is a known non-sender."""
    if not isinstance(membership, Mapping):
        raise AccessListUnavailable("a membership was not an object")
    kind = membership.get("type")
    if kind in _NOT_SENDERS:
        return None
    if kind != "USER":
        raise AccessListUnavailable("a membership had no recognised type")
    key = membership.get("preferredMemberKey")
    address = key.get("id") if isinstance(key, Mapping) else None
    if not isinstance(address, str) or not address.strip():
        raise AccessListUnavailable("a user membership had no address")
    return address.strip().lower()


def members(group: str, *, get: Get) -> frozenset[str]:
    """The addresses of the group's direct user members, lower-cased.

    Nested groups are not expanded and service accounts are skipped: neither is a person who
    sends mail.
    """
    try:
        lookup = get(f"{_API}/groups:lookup", {"groupKey.id": group})
        name = lookup.get("name") if isinstance(lookup, Mapping) else None
        if not isinstance(name, str) or not name.startswith("groups/"):
            raise AccessListUnavailable("the group lookup returned no name")
        addresses: set[str] = set()
        page_token = ""
        for page_number in range(_MAX_PAGES):
            # Without view=FULL the API leaves out each membership's type, which would drop
            # every member and leave a silently empty list.
            params = {"pageSize": _PAGE_SIZE, "view": "FULL"}
            if page_token:
                params["pageToken"] = page_token
            page = get(f"{_API}/{name}/memberships", params)
            if not isinstance(page, Mapping):
                raise AccessListUnavailable("a memberships page was not an object")
            page_token = page.get("nextPageToken") or ""
            if not isinstance(page_token, str):
                raise AccessListUnavailable("a memberships page had an unreadable page token")
            if "memberships" not in page:
                # The API leaves the key out for a group with no members. Anywhere else a
                # missing list would make a shorter list, so it is refused.
                if page_number == 0 and not page_token:
                    return frozenset()
                raise AccessListUnavailable("a memberships page had no memberships")
            memberships = page["memberships"]
            if not isinstance(memberships, list):
                raise AccessListUnavailable("a memberships page's memberships were not a list")
            for membership in memberships:
                address = _address(membership)
                if address is not None:
                    addresses.add(address)
            if not page_token:
                return frozenset(addresses)
    except AccessListUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 — any read failure means no list, whatever its type
        raise AccessListUnavailable(type(exc).__name__) from exc
    raise AccessListUnavailable("the group has more pages than are read")


def live_get() -> Get:
    """An authorised GET as the runtime service account itself."""
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=[_SCOPE])
    session = AuthorizedSession(credentials)
    headers: dict[str, str] = {}
    quota_project = getattr(credentials, "quota_project_id", None)
    if quota_project:
        headers["x-goog-user-project"] = quota_project

    def get(url: str, params: Mapping[str, str]) -> Mapping[str, Any]:
        response = session.get(
            url, params=dict(params), headers=dict(headers), timeout=_TIMEOUT_SECONDS
        )
        response.raise_for_status()
        body: Mapping[str, Any] = response.json()
        return body

    return get
