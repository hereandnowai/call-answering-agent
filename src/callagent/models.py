"""CRM schema: contacts and the calls the agent handled for them."""

from __future__ import annotations

import enum
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Category(str, enum.Enum):
    """What the call turned out to be. Drives whether the owner is woken up."""

    BUSINESS_LEAD = "business_lead"
    EXISTING_CUSTOMER = "existing_customer"
    SUPPORT = "support"
    PERSONAL = "personal"
    RECRUITMENT = "recruitment"
    VENDOR = "vendor"
    SALES_PITCH = "sales_pitch"
    SPAM = "spam"
    WRONG_NUMBER = "wrong_number"
    UNCLEAR = "unclear"


#: Categories the owner never needs to see in real time.
IGNORABLE = {Category.SPAM, Category.SALES_PITCH, Category.WRONG_NUMBER}


class CallStatus(str, enum.Enum):
    NEW = "new"
    NOTIFIED = "notified"
    CALLED_BACK = "called_back"
    IGNORED = "ignored"


class Contact(Base):
    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(120))
    company: Mapped[str | None] = mapped_column(String(160))
    email: Mapped[str | None] = mapped_column(String(160))
    notes: Mapped[str | None] = mapped_column(Text)
    #: Blocked numbers get a curt message and an immediate hangup.
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    #: Set once a caller is known-good, so the agent greets them warmly.
    is_vip: Mapped[bool] = mapped_column(Boolean, default=False)
    call_count: Mapped[int] = mapped_column(Integer, default=0)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    calls: Mapped[list[Call]] = relationship(
        back_populates="contact", order_by="Call.started_at.desc()"
    )


class Call(Base):
    __tablename__ = "calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    call_sid: Mapped[str | None] = mapped_column(String(64), index=True)
    stream_sid: Mapped[str | None] = mapped_column(String(64))

    from_number: Mapped[str] = mapped_column(String(24), index=True)
    to_exophone: Mapped[str | None] = mapped_column(String(24))
    #: Which of the owner's real numbers the caller originally dialled.
    owner_number: Mapped[str | None] = mapped_column(String(24))

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)

    #: [{"role": "assistant"|"user", "text": ...}, ...]
    transcript: Mapped[list | None] = mapped_column(JSON)

    # ── Triage output ────────────────────────────────────────────────────────
    category: Mapped[Category | None] = mapped_column(Enum(Category))
    summary: Mapped[str | None] = mapped_column(Text)
    caller_name: Mapped[str | None] = mapped_column(String(120))
    caller_company: Mapped[str | None] = mapped_column(String(160))
    intent: Mapped[str | None] = mapped_column(Text)
    #: 1 (ignore) .. 5 (call back right now)
    urgency: Mapped[int | None] = mapped_column(Integer, index=True)
    callback_required: Mapped[bool] = mapped_column(Boolean, default=False)
    callback_number: Mapped[str | None] = mapped_column(String(24))
    callback_window: Mapped[str | None] = mapped_column(String(120))
    #: Anything worth keeping that isn't a first-class column.
    key_details: Mapped[dict | None] = mapped_column(JSON)
    triage_error: Mapped[str | None] = mapped_column(Text)

    status: Mapped[CallStatus] = mapped_column(Enum(CallStatus), default=CallStatus.NEW)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id"))
    contact: Mapped[Contact | None] = relationship(back_populates="calls")

    @property
    def is_actionable(self) -> bool:
        return self.category not in IGNORABLE if self.category else True

    def to_dict(self) -> dict:
        """Flat representation, used for the API and the outbound CRM webhook."""
        return {
            "id": self.id,
            "call_sid": self.call_sid,
            "from_number": self.from_number,
            "owner_number": self.owner_number,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "duration_seconds": self.duration_seconds,
            "category": self.category.value if self.category else None,
            "summary": self.summary,
            "caller_name": self.caller_name,
            "caller_company": self.caller_company,
            "intent": self.intent,
            "urgency": self.urgency,
            "callback_required": self.callback_required,
            "callback_number": self.callback_number,
            "callback_window": self.callback_window,
            "key_details": self.key_details,
            "status": self.status.value if self.status else None,
            "transcript": self.transcript,
        }
