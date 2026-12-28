"""Post-call analysis: transcript in, structured CRM record out."""

from __future__ import annotations

import anthropic
from loguru import logger
from pydantic import BaseModel, Field

from .config import get_settings
from .models import Call, Category, Contact
from .prompts import build_triage_prompt


class TriageResult(BaseModel):
    """Schema Claude is constrained to fill. Mirrors the triage columns on Call."""

    category: Category
    urgency: int = Field(ge=1, le=5)
    summary: str
    intent: str
    caller_name: str | None = None
    caller_company: str | None = None
    callback_required: bool
    callback_number: str | None = None
    callback_window: str | None = Field(
        default=None, description="When the caller asked to be reached, verbatim if stated."
    )
    key_details: dict[str, str] = Field(default_factory=dict)


def _render_transcript(transcript: list[dict] | None) -> str:
    if not transcript:
        return "(The call produced no transcript. The caller likely said nothing.)"
    lines = []
    for turn in transcript:
        who = "Receptionist" if turn.get("role") == "assistant" else "Caller"
        text = (turn.get("text") or "").strip()
        if text:
            lines.append(f"{who}: {text}")
    return "\n".join(lines) or "(No speech was transcribed.)"


def triage_call(call: Call, contact: Contact | None = None) -> TriageResult | None:
    """Run triage and write the result onto `call`. Returns None if it failed.

    A failure is recorded on the call rather than raised, so a bad triage never
    loses the transcript or blocks the notification.
    """
    settings = get_settings()
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    known = ""
    if contact and contact.call_count > 1:
        known = (
            f"\n\nContext: this number has called {contact.call_count} times before"
            + (f", and is on file as {contact.name}" if contact.name else "")
            + "."
        )

    user_content = (
        f"Call from {call.from_number} to {call.owner_number or 'the business line'}, "
        f"lasting {call.duration_seconds or 0} seconds.{known}\n\n"
        f"TRANSCRIPT\n{_render_transcript(call.transcript)}"
    )

    try:
        response = client.messages.parse(
            model=settings.triage_model,
            max_tokens=4000,
            system=build_triage_prompt(
                owner_name=settings.owner_name, business_name=settings.business_name
            ),
            messages=[{"role": "user", "content": user_content}],
            output_format=TriageResult,
        )
    except anthropic.APIError as exc:
        logger.error(f"Triage API call failed for call {call.id}: {exc}")
        call.triage_error = str(exc)
        return None

    if response.stop_reason == "refusal":
        logger.error(f"Triage refused for call {call.id}: {response.stop_details}")
        call.triage_error = "Model declined to triage this transcript."
        return None

    result = response.parsed_output
    if result is None:
        call.triage_error = "Model returned no parsed output."
        return None

    apply_triage(call, result)
    return result


def apply_triage(call: Call, result: TriageResult) -> None:
    """Copy a triage result onto the call row."""
    call.category = result.category
    call.urgency = result.urgency
    call.summary = result.summary
    call.intent = result.intent
    call.caller_name = result.caller_name
    call.caller_company = result.caller_company
    call.callback_required = result.callback_required
    # Fall back to the number they rang in on when they didn't name another.
    call.callback_number = result.callback_number or call.from_number
    call.callback_window = result.callback_window
    call.key_details = result.key_details or None
    call.triage_error = None


def enrich_contact(contact: Contact, result: TriageResult) -> None:
    """Let a call teach the CRM about the caller, without overwriting good data."""
    if result.caller_name and not contact.name:
        contact.name = result.caller_name
    if result.caller_company and not contact.company:
        contact.company = result.caller_company
