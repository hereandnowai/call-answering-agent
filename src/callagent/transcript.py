"""Pulling the spoken conversation out of an LLM context.

Kept free of Pipecat imports so it can be tested without the audio stack.
"""

from __future__ import annotations

from typing import Any


def _extract_text(content: Any) -> str:
    """LLMContext messages carry either a plain string or a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(part.get("text", ""))
            elif isinstance(part, str):
                parts.append(part)
        return " ".join(p for p in parts if p)
    return ""


def collect_transcript(context: Any) -> list[dict]:
    """Extract the spoken turns from a Pipecat LLMContext.

    Drops the seeded developer instruction and any tool plumbing, leaving just
    what was actually said on the call.
    """
    turns = []
    for message in context.messages:
        if isinstance(message, dict):
            role, content = message.get("role"), message.get("content")
        else:
            role = getattr(message, "role", None)
            content = getattr(message, "content", None)

        if role not in ("user", "assistant"):
            continue
        text = _extract_text(content).strip()
        if text:
            turns.append({"role": role, "text": text})
    return turns
