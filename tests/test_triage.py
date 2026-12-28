"""Tests for the parts that run without a phone line or an API key."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from callagent.models import Call, Category, Contact
from callagent.notify.base import format_alert, format_sms
from callagent.notify.email import format_digest
from callagent.phone import normalize
from callagent.transcript import collect_transcript
from callagent.triage import TriageResult, _render_transcript, apply_triage, enrich_contact


class FakeContext:
    """Stands in for a Pipecat LLMContext."""

    def __init__(self, messages):
        self.messages = messages


def make_call(**kwargs) -> Call:
    defaults = {
        "from_number": "+919876543210",
        "owner_number": "+919700000001",
        "started_at": datetime(2026, 9, 3, 14, 30, tzinfo=UTC),
        "duration_seconds": 42,
    }
    return Call(**{**defaults, **kwargs})


# ─── Phone normalisation ─────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "raw",
    ["9700000001", "09700000001", "919700000001", "+919700000001", "+91 97000 00001"],
)
def test_indian_numbers_normalise_to_one_key(raw):
    """Exotel varies the format; a repeat caller must still match one contact."""
    assert normalize(raw) == "+919700000001"


def test_unparseable_number_still_returns_a_stable_key():
    assert normalize("blocked") == "blocked"
    assert normalize(None) == ""


# ─── Transcript extraction ───────────────────────────────────────────────────

def test_collect_transcript_keeps_only_spoken_turns():
    context = FakeContext([
        {"role": "developer", "content": "Greet the caller now."},
        {"role": "assistant", "content": "Hello, this is Aria."},
        {"role": "user", "content": "Hi, this is Suresh from Zenith."},
        {"role": "system", "content": "ignore me"},
    ])
    assert collect_transcript(context) == [
        {"role": "assistant", "text": "Hello, this is Aria."},
        {"role": "user", "text": "Hi, this is Suresh from Zenith."},
    ]


def test_collect_transcript_handles_content_part_lists():
    """Claude returns content as a list of blocks once tools are in play."""
    context = FakeContext([
        {"role": "assistant", "content": [
            {"type": "text", "text": "Got it."},
            {"type": "tool_use", "name": "end_call"},
        ]},
    ])
    assert collect_transcript(context) == [{"role": "assistant", "text": "Got it."}]


def test_collect_transcript_drops_empty_turns():
    context = FakeContext([{"role": "assistant", "content": "  "}])
    assert collect_transcript(context) == []


# ─── Triage application ──────────────────────────────────────────────────────

def test_apply_triage_defaults_callback_to_the_calling_number():
    call = make_call()
    apply_triage(call, TriageResult(
        category=Category.BUSINESS_LEAD, urgency=4, summary="Wants a quote.",
        intent="Get a quote", callback_required=True, callback_number=None,
    ))
    assert call.callback_number == "+919876543210"
    assert call.urgency == 4


def test_apply_triage_prefers_a_number_the_caller_gave():
    call = make_call()
    apply_triage(call, TriageResult(
        category=Category.BUSINESS_LEAD, urgency=4, summary="s", intent="i",
        callback_required=True, callback_number="+919000000001",
    ))
    assert call.callback_number == "+919000000001"


def test_spam_is_not_actionable():
    call = make_call(category=Category.SPAM)
    assert call.is_actionable is False
    assert make_call(category=Category.BUSINESS_LEAD).is_actionable is True


def test_enrich_contact_never_overwrites_known_good_data():
    contact = Contact(phone="+919876543210", name="Suresh Kumar", company=None)
    enrich_contact(contact, TriageResult(
        category=Category.BUSINESS_LEAD, urgency=3, summary="s", intent="i",
        caller_name="Suresh", caller_company="Zenith Motors", callback_required=False,
    ))
    assert contact.name == "Suresh Kumar"      # kept
    assert contact.company == "Zenith Motors"  # filled in


def test_render_transcript_handles_a_silent_call():
    assert "no transcript" in _render_transcript(None).lower()
    assert "no speech" in _render_transcript([{"role": "user", "text": ""}]).lower()


# ─── Formatting ──────────────────────────────────────────────────────────────

def test_alert_leads_with_who_and_includes_the_callback():
    call = make_call(
        caller_name="Suresh", caller_company="Zenith Motors", urgency=5,
        category=Category.BUSINESS_LEAD, summary="Wants 200 units by Friday.",
        callback_required=True, callback_number="+919000000001",
        callback_window="before 6pm",
    )
    alert = format_alert(call)
    assert alert.startswith("Suresh (Zenith Motors)")
    assert "URGENT" in alert
    assert "+919000000001 (before 6pm)" in alert


def test_sms_stays_within_one_message():
    call = make_call(caller_name="Suresh", urgency=4, summary="x" * 500,
                     callback_number="+919000000001")
    assert len(format_sms(call)) < 320


def test_digest_separates_actionable_from_filtered():
    calls = [
        make_call(category=Category.BUSINESS_LEAD, urgency=5, summary="Big order."),
        make_call(category=Category.SPAM, urgency=1, summary="Robocall."),
        make_call(category=Category.SALES_PITCH, urgency=1, summary="SEO pitch."),
    ]
    subject, body = format_digest(calls)
    assert "1 to review, 2 filtered" in subject
    assert "Big order." in body
    assert "NEEDS YOU" in body
    assert body.index("Big order.") < body.index("FILTERED")
