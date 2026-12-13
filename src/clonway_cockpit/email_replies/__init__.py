"""An agent answers an allow-listed sender's email.

This package holds the parts every worker shares: the sender gate, the sender's own words, the
record of handled messages, the access-list read, the check loop and the per-agent entry point
:func:`check_for`.
"""

from clonway_cockpit.email_replies.access_list import AccessListUnavailable
from clonway_cockpit.email_replies.check import CheckOutcome, TurnResult
from clonway_cockpit.email_replies.entry import check_for

__all__ = ["AccessListUnavailable", "CheckOutcome", "TurnResult", "check_for"]
