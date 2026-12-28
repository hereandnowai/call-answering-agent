"""Email: one message per important call, plus the end-of-day digest."""

from __future__ import annotations

import asyncio
import smtplib
from email.message import EmailMessage

from ..config import Settings
from ..models import Call
from .base import URGENCY_LABEL, format_alert, headline


class EmailNotifier:
    name = "email"

    def __init__(self, settings: Settings):
        self._s = settings

    @property
    def is_configured(self) -> bool:
        return bool(self._s.smtp_host and self._s.email_to and self._s.email_from)

    async def send(self, call: Call) -> None:
        subject = f"[{URGENCY_LABEL.get(call.urgency or 1, '')}] {headline(call)}"
        await self.send_raw(subject, format_alert(call))

    async def send_raw(self, subject: str, body: str) -> None:
        # smtplib is blocking, so keep it off the event loop.
        await asyncio.to_thread(self._send_sync, subject, body)

    def _send_sync(self, subject: str, body: str) -> None:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = self._s.email_from
        message["To"] = self._s.email_to
        message.set_content(body)

        with smtplib.SMTP(self._s.smtp_host, self._s.smtp_port, timeout=30) as smtp:
            smtp.starttls()
            if self._s.smtp_user:
                smtp.login(self._s.smtp_user, self._s.smtp_password)
            smtp.send_message(message)


def format_digest(calls: list[Call]) -> tuple[str, str]:
    """Build the daily digest. Actionable calls in full, the rest as a tally."""
    actionable = [c for c in calls if c.is_actionable]
    filtered = [c for c in calls if not c.is_actionable]
    actionable.sort(key=lambda c: (-(c.urgency or 0), c.started_at))

    subject = f"Call digest: {len(actionable)} to review, {len(filtered)} filtered"

    lines = [f"{len(calls)} call(s) answered.", ""]
    if actionable:
        lines.append("=" * 60)
        lines.append("NEEDS YOU")
        lines.append("=" * 60)
        for call in actionable:
            lines += ["", format_alert(call), "-" * 40]
    else:
        lines.append("Nothing needed your attention.")

    if filtered:
        lines += ["", "=" * 60, f"FILTERED ({len(filtered)})", "=" * 60]
        for call in filtered:
            label = (call.category.value if call.category else "unclear").replace("_", " ")
            lines.append(f"  {call.from_number} - {label} - {(call.summary or '')[:70]}")

    return subject, "\n".join(lines)
