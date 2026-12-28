"""Tests for the websocket handshake, auth, and the CRM API."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from callagent.db import init_db
from callagent.server import _read_start_event, app

AUTH = ("admin", "test-pass")


@pytest.fixture(scope="module")
def client():
    init_db()
    with TestClient(app) as c:
        yield c


class FakeWebSocket:
    """Replays a scripted sequence of Exotel frames."""

    def __init__(self, frames: list[str]):
        self._frames = list(frames)

    async def receive_text(self) -> str:
        if not self._frames:
            raise AssertionError("handler read more frames than were scripted")
        return self._frames.pop(0)


START = json.dumps({
    "event": "start",
    "sequence_number": 1,
    "stream_sid": "stream-abc",
    "start": {
        "stream_sid": "stream-abc",
        "call_sid": "call-xyz",
        "account_sid": "acct",
        "from": "09876543210",
        "to": "+915066000000",
        "custom_parameters": {},
        "media_format": {"encoding": "pcm", "sample_rate": "8000", "bit_rate": "16"},
    },
})


# ─── Start-event parsing ─────────────────────────────────────────────────────

async def test_start_event_yields_a_session_with_a_normalised_caller():
    session = await _read_start_event(FakeWebSocket([json.dumps({"event": "connected"}), START]))
    assert session is not None
    assert session.stream_sid == "stream-abc"
    assert session.call_sid == "call-xyz"
    assert session.from_number == "+919876543210"   # 09876543210 normalised
    assert session.to_exophone == "+915066000000"


async def test_exophone_resolves_to_the_number_the_caller_actually_dialled():
    session = await _read_start_event(FakeWebSocket([START]))
    assert session.owner_number == "+919700000001"


async def test_custom_parameters_override_the_exophone_map():
    """Per-flow custom_parameters let one Exophone front several lines."""
    payload = json.loads(START)
    payload["start"]["custom_parameters"] = {"owner": "+919700000002"}
    session = await _read_start_event(FakeWebSocket([json.dumps(payload)]))
    assert session.owner_number == "+919700000002"


async def test_start_event_is_found_after_unexpected_leading_frames():
    frames = [json.dumps({"event": "connected"}), json.dumps({"event": "mark"}), START]
    session = await _read_start_event(FakeWebSocket(frames))
    assert session is not None and session.from_number == "+919876543210"


async def test_missing_start_event_returns_none_rather_than_raising():
    frames = [json.dumps({"event": "connected"})] * 4
    assert await _read_start_event(FakeWebSocket(frames)) is None


async def test_malformed_json_returns_none():
    assert await _read_start_event(FakeWebSocket(["{not json"])) is None


# ─── Websocket auth ──────────────────────────────────────────────────────────

def test_websocket_rejects_a_missing_token(client):
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/exotel/stream") as ws:
        ws.receive_text()


def test_websocket_rejects_a_wrong_token(client):
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/exotel/stream?token=wrong") as ws,
    ):
        ws.receive_text()


# ─── HTTP surface ────────────────────────────────────────────────────────────

def test_health_needs_no_auth(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_dashboard_requires_auth(client):
    assert client.get("/").status_code == 401


def test_dashboard_renders_when_authenticated(client):
    response = client.get("/", auth=AUTH)
    assert response.status_code == 200
    assert "Call log" in response.text


def test_api_requires_auth(client):
    assert client.get("/api/calls").status_code == 401


def test_api_lists_calls(client):
    response = client.get("/api/calls", auth=AUTH)
    assert response.status_code == 200 and isinstance(response.json(), list)


def test_unknown_call_is_a_404(client):
    assert client.get("/api/calls/999999", auth=AUTH).status_code == 404


def test_blocking_a_number_persists_and_normalises_it(client):
    response = client.post("/api/contacts/09876543211/block", auth=AUTH)
    assert response.status_code == 200
    assert response.json() == {"phone": "+919876543211", "is_blocked": True}
    # And it round-trips off again.
    off = client.post("/api/contacts/+919876543211/block?blocked=false", auth=AUTH)
    assert off.json()["is_blocked"] is False


def test_marking_vip_persists(client):
    response = client.post("/api/contacts/9876543212/vip", auth=AUTH)
    assert response.json() == {"phone": "+919876543212", "is_vip": True}


def test_bad_status_is_rejected(client):
    from callagent.db import session_scope
    from callagent.models import Call

    with session_scope() as db:
        call = Call(from_number="+919876543210")
        db.add(call)
        db.flush()
        call_id = call.id

    assert client.post(f"/api/calls/{call_id}/status?new_status=nonsense", auth=AUTH).status_code == 400
    good = client.post(f"/api/calls/{call_id}/status?new_status=called_back", auth=AUTH)
    assert good.json()["status"] == "called_back"
