"""Notification fan-out.

Every configured channel gets a shot at each alert. One channel failing never
stops the others, and never fails the call that triggered it.
"""

from __future__ import annotations

import asyncio

import httpx
from loguru import logger

from ..config import Settings, get_settings
from ..models import Call, CallStatus, utcnow
from .base import Notifier
from .channels import SlackNotifier, SmsNotifier, TelegramNotifier, WhatsAppNotifier
from .email import EmailNotifier, format_digest

__all__ = ["EmailNotifier", "build_notifiers", "dispatch", "format_digest", "post_to_crm"]


def build_notifiers(settings: Settings | None = None) -> list[Notifier]:
    settings = settings or get_settings()
    candidates: list[Notifier] = [
        TelegramNotifier(settings),
        SlackNotifier(settings),
        WhatsAppNotifier(settings),
        SmsNotifier(settings),
        EmailNotifier(settings),
    ]
    return [n for n in candidates if n.is_configured]


def should_notify(call: Call, settings: Settings) -> bool:
    """Spam and sales never interrupt. Everything else clears the threshold."""
    if not call.is_actionable:
        return False
    return (call.urgency or 0) >= settings.notify_urgency_threshold


async def dispatch(call: Call, settings: Settings | None = None) -> list[str]:
    """Alert every configured channel. Returns the channels that succeeded."""
    settings = settings or get_settings()
    notifiers = build_notifiers(settings)
    if not notifiers:
        logger.warning("Call triaged but no notification channel is configured.")
        return []

    results = await asyncio.gather(
        *(n.send(call) for n in notifiers), return_exceptions=True
    )

    delivered = []
    for notifier, result in zip(notifiers, results):
        if isinstance(result, Exception):
            logger.error(f"Notification via {notifier.name} failed: {result!r}")
        else:
            delivered.append(notifier.name)

    if delivered:
        call.notified_at = utcnow()
        call.status = CallStatus.NOTIFIED
    return delivered


async def post_to_crm(call: Call, settings: Settings | None = None) -> bool:
    """Mirror the call into an external CRM, if one is configured."""
    settings = settings or get_settings()
    if not settings.crm_webhook_url:
        return False

    headers = {"Content-Type": "application/json"}
    if settings.crm_webhook_secret:
        headers["X-Webhook-Secret"] = settings.crm_webhook_secret

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as client:
            response = await client.post(
                settings.crm_webhook_url, json=call.to_dict(), headers=headers
            )
            response.raise_for_status()
        return True
    except httpx.HTTPError as exc:
        logger.error(f"CRM webhook failed for call {call.id}: {exc}")
        return False
