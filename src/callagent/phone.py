"""Phone number normalisation.

Exotel hands numbers over in several shapes for the same caller — 09876543210,
919876543210, +919876543210. Everything is normalised to E.164 on the way in so
a repeat caller matches the contact we already have.
"""

from __future__ import annotations

import phonenumbers

DEFAULT_REGION = "IN"


def normalize(raw: str | None, region: str = DEFAULT_REGION) -> str:
    """Best-effort E.164. Returns the trimmed input if it cannot be parsed."""
    if not raw:
        return ""
    candidate = raw.strip().replace(" ", "").replace("-", "")
    try:
        parsed = phonenumbers.parse(candidate, region)
        if phonenumbers.is_valid_number(parsed):
            return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        pass
    # Unparseable numbers still need a stable key (shortcodes, withheld CLI).
    return candidate


def pretty(number: str, region: str = DEFAULT_REGION) -> str:
    """Human-readable form for the dashboard."""
    try:
        parsed = phonenumbers.parse(number, region)
        return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.INTERNATIONAL)
    except phonenumbers.NumberParseException:
        return number
