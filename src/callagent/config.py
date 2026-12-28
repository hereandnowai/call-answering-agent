"""Runtime configuration, loaded from the environment / .env."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Core
    owner_name: str = "the owner"
    business_name: str = ""
    agent_name: str = "Aria"
    owner_numbers: Annotated[list[str], NoDecode] = Field(default_factory=list)
    public_base_url: str = "http://localhost:8080"

    # Claude
    anthropic_api_key: str = ""
    conversation_model: str = "claude-opus-5"
    triage_model: str = "claude-opus-5"

    # Speech
    deepgram_api_key: str = ""
    cartesia_api_key: str = ""
    cartesia_voice_id: str = "71a7ad14-091c-4e8e-a314-022ece01c121"

    # Exotel
    exotel_sid: str = ""
    exotel_api_key: str = ""
    exotel_api_token: str = ""
    exotel_subdomain: str = "api.exotel.com"
    exophone_map: Annotated[dict[str, str], NoDecode] = Field(default_factory=dict)
    stream_auth_token: str = ""

    # Call behaviour
    max_call_seconds: int = 180
    silence_hangup_seconds: int = 12

    # Notifications
    notify_urgency_threshold: int = 3
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    slack_webhook_url: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: str = ""
    whatsapp_to: str = ""
    whatsapp_template_name: str = "missed_call_alert"
    sms_enabled: bool = False
    sms_to: str = ""
    sms_sender_id: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    email_from: str = ""
    email_to: str = ""

    # Storage
    database_url: str = "sqlite:///./calls.db"
    crm_webhook_url: str = ""
    crm_webhook_secret: str = ""
    dashboard_user: str = "admin"
    dashboard_password: str = "change-me"

    @field_validator("owner_numbers", mode="before")
    @classmethod
    def _split_numbers(cls, v):
        """Accept "+91...,+91..." from the env, or a real list from code."""
        if isinstance(v, str):
            return [n.strip() for n in v.split(",") if n.strip()]
        return v

    @field_validator("exophone_map", mode="before")
    @classmethod
    def _parse_map(cls, v):
        if isinstance(v, str):
            return json.loads(v) if v.strip() else {}
        return v

    def owner_number_for(self, exophone: str) -> str:
        """Which of the owner's real numbers this Exophone fronts.

        Falls back to the first configured number when the Exophone is not in
        the map, so a single-line setup needs no mapping at all.
        """
        if exophone in self.exophone_map:
            return self.exophone_map[exophone]
        return self.owner_numbers[0] if self.owner_numbers else exophone


@lru_cache
def get_settings() -> Settings:
    return Settings()
