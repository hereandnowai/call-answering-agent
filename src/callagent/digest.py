"""End-of-day digest. Run from cron:

    0 20 * * *  cd /srv/call-agent && .venv/bin/python -m callagent.digest
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from loguru import logger
from sqlalchemy import select

from .config import get_settings
from .db import init_db, session_scope
from .models import Call, utcnow
from .notify.email import EmailNotifier, format_digest


async def send_digest(hours: int = 24) -> bool:
    settings = get_settings()
    notifier = EmailNotifier(settings)
    if not notifier.is_configured:
        logger.warning("Digest skipped: SMTP is not configured.")
        return False

    since = utcnow() - timedelta(hours=hours)
    with session_scope() as db:
        calls = db.scalars(
            select(Call).where(Call.started_at >= since).order_by(Call.started_at)
        ).all()
        db.expunge_all()

    if not calls:
        logger.info("Digest skipped: no calls in the window.")
        return False

    subject, body = format_digest(calls)
    await notifier.send_raw(subject, body)
    logger.info(f"Digest sent: {len(calls)} call(s).")
    return True


def main() -> None:
    init_db()
    asyncio.run(send_digest())


if __name__ == "__main__":
    main()
