"""Shared message formatting for every notification channel."""

from __future__ import annotations

from typing import Protocol

from ..models import Call

URGENCY_LABEL = {
    5: "URGENT - call back now",
    4: "Call back today",
    3: "Call back in a day or two",
    2: "Low priority",
    1: "No callback needed",
}


def headline(call: Call) -> str:
    who = call.caller_name or "Unknown caller"
    if call.caller_company:
        who = f"{who} ({call.caller_company})"
    return f"{who} - {call.from_number}"


def format_alert(call: Call, *, markdown: bool = False) -> str:
    """The per-call alert body. Kept short enough for a phone lock screen."""
    b = (lambda s: f"*{s}*") if markdown else (lambda s: s)

    lines = [
        b(headline(call)),
        (
            f"{URGENCY_LABEL.get(call.urgency or 1, 'Unknown')}"
            f" · {(call.category.value if call.category else 'unclear').replace('_', ' ')}"
        ),
        "",
        call.summary or "(no summary available)",
    ]
    if call.callback_required:
        target = call.callback_number or call.from_number
        window = f" ({call.callback_window})" if call.callback_window else ""
        lines += ["", f"Call back: {target}{window}"]
    if call.key_details:
        lines += [""] + [f"{k}: {v}" for k, v in call.key_details.items()]
    if call.owner_number:
        lines += ["", f"They dialled {call.owner_number}"]
    return "\n".join(lines)


def format_sms(call: Call) -> str:
    """A single SMS worth of the same information."""
    who = call.caller_name or call.from_number
    summary = (call.summary or "").replace("\n", " ")
    if len(summary) > 180:
        summary = summary[:177] + "..."
    return f"[{URGENCY_LABEL.get(call.urgency or 1, '')}] {who}: {summary} Call {call.callback_number or call.from_number}"


class Notifier(Protocol):
    name: str

    @property
    def is_configured(self) -> bool: ...

    async def send(self, call: Call) -> None: ...
