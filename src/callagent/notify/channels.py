"""Telegram, Slack, WhatsApp and SMS notifiers."""

from __future__ import annotations

import httpx
from loguru import logger

from ..config import Settings
from ..models import Call
from .base import format_alert, format_sms, headline

TIMEOUT = httpx.Timeout(15.0)


class TelegramNotifier:
    name = "telegram"

    def __init__(self, settings: Settings):
        self._token = settings.telegram_bot_token
        self._chat_id = settings.telegram_chat_id

    @property
    def is_configured(self) -> bool:
        return bool(self._token and self._chat_id)

    async def send(self, call: Call) -> None:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(
                f"https://api.telegram.org/bot{self._token}/sendMessage",
                json={
                    "chat_id": self._chat_id,
                    "text": format_alert(call, markdown=True),
                    "parse_mode": "Markdown",
                    # Tapping the number starts a call on mobile.
                    "reply_markup": {
                        "inline_keyboard": [[{
                            "text": f"Call {call.callback_number or call.from_number}",
                            "url": f"tel:{call.callback_number or call.from_number}",
                        }]]
                    },
                },
            )
            response.raise_for_status()


class SlackNotifier:
    name = "slack"

    def __init__(self, settings: Settings):
        self._url = settings.slack_webhook_url

    @property
    def is_configured(self) -> bool:
        return bool(self._url)

    async def send(self, call: Call) -> None:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(
                self._url, json={"text": format_alert(call, markdown=True)}
            )
            response.raise_for_status()


class WhatsAppNotifier:
    """Meta Cloud API. Outside the 24 hour window only templates may be sent,
    so this uses a pre-approved template with positional body parameters."""

    name = "whatsapp"

    def __init__(self, settings: Settings):
        self._phone_id = settings.whatsapp_phone_number_id
        self._token = settings.whatsapp_access_token
        self._to = settings.whatsapp_to
        self._template = settings.whatsapp_template_name

    @property
    def is_configured(self) -> bool:
        return bool(self._phone_id and self._token and self._to)

    async def send(self, call: Call) -> None:
        summary = (call.summary or "No summary").replace("\n", " ")[:900]
        params = [
            headline(call),
            summary,
            call.callback_number or call.from_number,
        ]
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(
                f"https://graph.facebook.com/v21.0/{self._phone_id}/messages",
                headers={"Authorization": f"Bearer {self._token}"},
                json={
                    "messaging_product": "whatsapp",
                    "to": self._to,
                    "type": "template",
                    "template": {
                        "name": self._template,
                        "language": {"code": "en"},
                        "components": [{
                            "type": "body",
                            "parameters": [{"type": "text", "text": p} for p in params],
                        }],
                    },
                },
            )
            if response.status_code >= 400:
                logger.error(f"WhatsApp rejected the message: {response.text}")
            response.raise_for_status()


class SmsNotifier:
    """SMS through Exotel. Indian regulation requires the template to be
    DLT-registered against your sender ID before this will deliver."""

    name = "sms"

    def __init__(self, settings: Settings):
        self._enabled = settings.sms_enabled
        self._sid = settings.exotel_sid
        self._key = settings.exotel_api_key
        self._token = settings.exotel_api_token
        self._subdomain = settings.exotel_subdomain
        self._to = settings.sms_to
        self._sender = settings.sms_sender_id

    @property
    def is_configured(self) -> bool:
        return bool(self._enabled and self._sid and self._key and self._token and self._to)

    async def send(self, call: Call) -> None:
        url = f"https://{self._subdomain}/v1/Accounts/{self._sid}/Sms/send.json"
        data = {"From": self._sender, "To": self._to, "Body": format_sms(call)}
        async with httpx.AsyncClient(timeout=TIMEOUT, auth=(self._key, self._token)) as client:
            response = await client.post(url, data={k: v for k, v in data.items() if v})
            response.raise_for_status()
