"""Bridge from Django to the ADK agent. One in-memory ADK session per web session."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from finops_agent.agent import root_agent
from finops_agent.config import Settings, use_settings

APP_NAME = "finops_helper"
_session_service = InMemorySessionService()
_runner = Runner(agent=root_agent, app_name=APP_NAME, session_service=_session_service)


@dataclass
class Answer:
    text: str
    sources: list[dict[str, Any]] = field(default_factory=list)


def _source_from_response(response: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(response, dict) or not response.get("ok") or "data_source" not in response:
        return None
    source: dict[str, Any] = {"data_source": response["data_source"]}
    for key in ("time_range", "current_range", "previous_range"):
        if key in response:
            source[key] = response[key]
    return source


async def _ask(settings: Settings, user_id: str, session_id: str, message: str) -> Answer:
    if await _session_service.get_session(app_name=APP_NAME, user_id=user_id, session_id=session_id) is None:
        await _session_service.create_session(app_name=APP_NAME, user_id=user_id, session_id=session_id)
    content = types.Content(role="user", parts=[types.Part(text=message)])
    text_parts: list[str] = []
    sources: list[dict[str, Any]] = []
    with use_settings(settings):
        async for event in _runner.run_async(user_id=user_id, session_id=session_id, new_message=content):
            if not event.content or not event.content.parts:
                continue
            for part in event.content.parts:
                if part.function_response is not None:
                    src = _source_from_response(part.function_response.response or {})
                    if src and src not in sources:
                        sources.append(src)
                if event.is_final_response() and part.text:
                    text_parts.append(part.text)
    return Answer(text="".join(text_parts) or "No answer was produced.", sources=sources)


def ask(settings: Settings, user_id: str, session_id: str, message: str) -> Answer:
    return asyncio.run(_ask(settings, user_id, session_id, message))
