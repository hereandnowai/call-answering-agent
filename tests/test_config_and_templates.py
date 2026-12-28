"""Regression tests for env parsing and the dashboard templates."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader

from callagent.config import Settings
from callagent.models import Call, CallStatus, Category, Contact
from callagent.phone import pretty

TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "callagent" / "templates"


# ─── Config ──────────────────────────────────────────────────────────────────

def test_owner_numbers_parse_from_a_comma_separated_env_string():
    """pydantic-settings JSON-decodes complex fields by default, which would
    reject this. The NoDecode annotation is what makes it work."""
    s = Settings(_env_file=None, owner_numbers="+919700000001,+919700000002,+919700000003")
    assert s.owner_numbers == ["+919700000001", "+919700000002", "+919700000003"]


def test_owner_numbers_tolerate_spaces_and_trailing_commas():
    s = Settings(_env_file=None, owner_numbers=" +919700000001 , +919700000002 ,")
    assert s.owner_numbers == ["+919700000001", "+919700000002"]


def test_exophone_map_parses_from_a_json_env_string():
    s = Settings(_env_file=None, exophone_map='{"+915066000000":"+919700000001"}')
    assert s.exophone_map == {"+915066000000": "+919700000001"}


def test_exophone_falls_back_to_the_first_owner_number_when_unmapped():
    """A single-line setup should need no mapping at all."""
    s = Settings(_env_file=None, owner_numbers="+919700000001", exophone_map="")
    assert s.owner_number_for("+915099999999") == "+919700000001"


def test_exophone_map_routes_each_line_to_its_own_number():
    s = Settings(
        _env_file=None,
        owner_numbers="+919700000002,+919700000001",
        exophone_map='{"+915066000001":"+919700000002","+915066000002":"+919700000001"}',
    )
    assert s.owner_number_for("+915066000002") == "+919700000001"
    assert s.owner_number_for("+915066000001") == "+919700000002"


# ─── Templates ───────────────────────────────────────────────────────────────

@pytest.fixture
def env():
    e = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=True)
    e.filters["pretty_phone"] = pretty
    return e


@pytest.fixture
def call():
    return Call(
        id=1, from_number="+919876543210", owner_number="+919700000001",
        started_at=datetime(2026, 9, 3, 14, 30, tzinfo=UTC), duration_seconds=47,
        category=Category.BUSINESS_LEAD, urgency=5, status=CallStatus.NOTIFIED,
        summary="Wants 200 units by Friday.", intent="Place a bulk order",
        caller_name="Suresh", caller_company="Zenith Motors",
        callback_required=True, callback_number="+919000000001", callback_window="before 6pm",
        key_details={"quantity": "200 units"},
        transcript=[{"role": "assistant", "text": "Hello."}, {"role": "user", "text": "Suresh here."}],
    )


def test_call_list_renders(env, call):
    html = env.get_template("calls.html").render(
        calls=[call], callbacks=[call], counts={"business_lead": 1}, owner="Ruthran"
    )
    assert "Suresh" in html and "Zenith Motors" in html
    assert "Wants 200 units by Friday." in html
    assert 'class="card u5"' in html          # urgency drives the colour
    assert 'href="/calls/1"' in html


def test_call_list_renders_with_no_calls(env):
    html = env.get_template("calls.html").render(
        calls=[], callbacks=[], counts={}, owner="Ruthran"
    )
    assert "No calls yet." in html and "Nothing waiting." in html


def test_call_detail_renders_transcript_and_tel_link(env, call):
    html = env.get_template("call_detail.html").render(
        call=call, contact=Contact(phone="+919876543210", call_count=3)
    )
    assert 'href="tel:+919000000001"' in html   # tappable on a phone
    assert "Suresh here." in html
    assert "before 6pm" in html
    assert "200 units" in html
    assert "3 call(s) from this number" in html


def test_call_detail_survives_an_untriaged_call(env):
    """A call whose triage failed must still show its transcript."""
    bare = Call(
        id=2, from_number="+919876543210",
        started_at=datetime(2026, 9, 3, 14, 30, tzinfo=UTC),
        transcript=[{"role": "user", "text": "Hello?"}],
        triage_error="API timeout",
    )
    html = env.get_template("call_detail.html").render(call=bare, contact=None)
    assert "Not triaged." in html
    assert "Hello?" in html
    assert "API timeout" in html
