"""FastAPI app: the Exotel websocket endpoint, the CRM API, and the dashboard."""

from __future__ import annotations

import asyncio
import json
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, status
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from loguru import logger
from sqlalchemy import func, select

from .config import get_settings
from .db import get_or_create_contact, init_db, session_scope
from .models import Call, CallStatus, Category, Contact, utcnow
from .notify import dispatch, post_to_crm, should_notify
from .phone import normalize, pretty
from .pipeline import CallSession, run_call
from .triage import enrich_contact, triage_call

settings = get_settings()
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.filters["pretty_phone"] = pretty


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    logger.info(
        f"Ready. Answering for {settings.owner_name} on "
        f"{', '.join(settings.owner_numbers) or '(no numbers configured)'}"
    )
    yield


app = FastAPI(title="Call Answering Agent", lifespan=lifespan)
security = HTTPBasic()


def require_dashboard_auth(credentials: HTTPBasicCredentials = Depends(security)) -> str:
    """Constant-time basic auth for the dashboard and the CRM API."""
    user_ok = secrets.compare_digest(credentials.username, settings.dashboard_user)
    pass_ok = secrets.compare_digest(credentials.password, settings.dashboard_password)
    if not (user_ok and pass_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


# ─── The call itself ─────────────────────────────────────────────────────────

@app.websocket("/exotel/stream")
async def exotel_stream(websocket: WebSocket, token: str = Query(default="")) -> None:
    """Exotel's Voicebot applet connects here for the duration of a call."""
    if settings.stream_auth_token and not secrets.compare_digest(
        token, settings.stream_auth_token
    ):
        logger.warning("Rejected a stream connection with a bad token.")
        await websocket.close(code=1008)
        return

    await websocket.accept()

    session = await _read_start_event(websocket)
    if session is None:
        await websocket.close(code=1003)
        return

    # Look up who this is before the greeting, so the agent can use their name.
    with session_scope() as db:
        contact = get_or_create_contact(db, session.from_number)
        contact.call_count += 1
        blocked = contact.is_blocked
        # Flush emits the UPDATE before detaching; expunging a dirty object
        # would silently drop the increment.
        db.flush()
        db.expunge(contact)

    if blocked:
        logger.info(f"Blocked number {session.from_number} hung up on.")
        await websocket.close(code=1000)
        return

    started = utcnow()
    try:
        await run_call(websocket, session, settings, contact)
    except Exception:
        logger.exception(f"[{session.stream_sid}] call failed")
    finally:
        # Persist and triage regardless of how the call ended, so a crash mid
        # call still leaves the owner with whatever was said.
        await _finalize_call(session, started)


async def _read_start_event(websocket: WebSocket) -> CallSession | None:
    """Consume Exotel's `connected` and `start` frames.

    These carry the caller's number and must be read before the Pipecat
    transport takes over the socket.
    """
    try:
        for _ in range(4):  # tolerate an unexpected frame or two before `start`
            raw = await asyncio.wait_for(websocket.receive_text(), timeout=10)
            message = json.loads(raw)
            if message.get("event") != "start":
                continue

            start = message.get("start", {})
            exophone = normalize(start.get("to"))
            return CallSession(
                stream_sid=message.get("stream_sid") or start.get("stream_sid", ""),
                call_sid=start.get("call_sid"),
                from_number=normalize(start.get("from")),
                to_exophone=exophone,
                owner_number=(
                    normalize(start.get("custom_parameters", {}).get("owner"))
                    or settings.owner_number_for(exophone)
                ),
            )
    except (TimeoutError, json.JSONDecodeError, KeyError) as exc:
        logger.error(f"Could not read the Exotel start event: {exc!r}")
    return None


async def _finalize_call(session: CallSession, started: datetime) -> None:
    """Store the call, triage it, then notify — in that order.

    Storing first means a triage or notification failure never loses the
    transcript.
    """
    ended = utcnow()
    result = None
    with session_scope() as db:
        contact = get_or_create_contact(db, session.from_number)
        call = Call(
            call_sid=session.call_sid,
            stream_sid=session.stream_sid,
            from_number=session.from_number,
            to_exophone=session.to_exophone,
            owner_number=session.owner_number,
            started_at=started,
            ended_at=ended,
            duration_seconds=int((ended - started).total_seconds()),
            transcript=session.transcript,
            contact_id=contact.id,
        )
        db.add(call)
        db.flush()

        # Triage is a blocking SDK call; keep it off the event loop.
        result = await asyncio.to_thread(triage_call, call, contact)
        if result:
            enrich_contact(contact, result)
        db.flush()
        db.expunge(call)

    if result:
        await post_to_crm(call)
        if should_notify(call, settings):
            delivered = await dispatch(call, settings)
            if delivered:
                with session_scope() as db:
                    db.merge(call)
            logger.info(f"[{session.stream_sid}] notified via {delivered or 'nothing'}")
        else:
            logger.info(
                f"[{session.stream_sid}] filtered as "
                f"{call.category.value if call.category else 'unknown'}, not notifying"
            )


# ─── CRM API ─────────────────────────────────────────────────────────────────

@app.get("/api/calls")
async def list_calls(
    _user: str = Depends(require_dashboard_auth),
    category: str | None = None,
    min_urgency: int = 0,
    days: int = 30,
    limit: int = 100,
) -> JSONResponse:
    since = utcnow() - timedelta(days=days)
    with session_scope() as db:
        stmt = (
            select(Call)
            .where(Call.started_at >= since, Call.urgency >= min_urgency)
            .order_by(Call.started_at.desc())
            .limit(limit)
        )
        if category:
            stmt = stmt.where(Call.category == Category(category))
        calls = db.scalars(stmt).all()
        return JSONResponse([c.to_dict() for c in calls])


@app.get("/api/calls/{call_id}")
async def get_call(call_id: int, _user: str = Depends(require_dashboard_auth)) -> JSONResponse:
    with session_scope() as db:
        call = db.get(Call, call_id)
        if call is None:
            raise HTTPException(status_code=404, detail="No such call")
        return JSONResponse(call.to_dict())


@app.post("/api/calls/{call_id}/status")
async def set_status(
    call_id: int, new_status: str, _user: str = Depends(require_dashboard_auth)
) -> JSONResponse:
    with session_scope() as db:
        call = db.get(Call, call_id)
        if call is None:
            raise HTTPException(status_code=404, detail="No such call")
        try:
            call.status = CallStatus(new_status)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Bad status: {new_status}") from None
        return JSONResponse({"id": call_id, "status": call.status.value})


@app.post("/api/contacts/{phone}/block")
async def block_contact(
    phone: str, blocked: bool = True, _user: str = Depends(require_dashboard_auth)
) -> JSONResponse:
    """Blocked numbers are hung up on without ever reaching the agent."""
    with session_scope() as db:
        contact = get_or_create_contact(db, normalize(phone))
        contact.is_blocked = blocked
        return JSONResponse({"phone": contact.phone, "is_blocked": contact.is_blocked})


@app.post("/api/contacts/{phone}/vip")
async def vip_contact(
    phone: str, vip: bool = True, _user: str = Depends(require_dashboard_auth)
) -> JSONResponse:
    with session_scope() as db:
        contact = get_or_create_contact(db, normalize(phone))
        contact.is_vip = vip
        return JSONResponse({"phone": contact.phone, "is_vip": contact.is_vip})


# ─── Dashboard ───────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, _user: str = Depends(require_dashboard_auth)):
    since = utcnow() - timedelta(days=30)
    with session_scope() as db:
        calls = db.scalars(
            select(Call).where(Call.started_at >= since).order_by(Call.started_at.desc()).limit(200)
        ).all()
        counts = dict(
            db.execute(
                select(Call.category, func.count(Call.id))
                .where(Call.started_at >= since)
                .group_by(Call.category)
            ).all()
        )
    callbacks = [c for c in calls if c.callback_required and c.status == CallStatus.NOTIFIED]
    return templates.TemplateResponse(
        request,
        "calls.html",
        {
            "calls": calls,
            "callbacks": callbacks,
            "counts": {(k.value if k else "unknown"): v for k, v in counts.items()},
            "owner": settings.owner_name,
        },
    )


@app.get("/calls/{call_id}", response_class=HTMLResponse)
async def call_detail(
    request: Request, call_id: int, _user: str = Depends(require_dashboard_auth)
):
    with session_scope() as db:
        call = db.get(Call, call_id)
        if call is None:
            raise HTTPException(status_code=404, detail="No such call")
        contact = db.get(Contact, call.contact_id) if call.contact_id else None
        db.expunge_all()
    return templates.TemplateResponse(
        request, "call_detail.html", {"call": call, "contact": contact}
    )
