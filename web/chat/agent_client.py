"""Bridge from Django to the ADK agent. One ADK session per web session (in-memory, or Postgres when configured)."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Any

from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, InMemorySessionService
from google.genai import types

from finops_agent.agent import SPECIALISTS, root_agent
from finops_agent.config import Settings, use_settings

APP_NAME = "finops_helper"


def _make_session_service() -> BaseSessionService:
    """Persistent sessions when DJANGO_DB_NAME is set (same Postgres as Django); otherwise in-memory."""
    name = os.environ.get("DJANGO_DB_NAME")
    if not name:
        return InMemorySessionService()
    from google.adk.sessions import DatabaseSessionService  # needs the "postgres" extra (sqlalchemy, asyncpg)
    from sqlalchemy.engine import URL

    host = os.environ.get("DJANGO_DB_HOST", "")
    # A host starting with "/" is a Unix socket directory (Cloud SQL on Cloud Run).
    query = {"host": host} if host.startswith("/") else {}
    url = URL.create(
        "postgresql+asyncpg",
        username=os.environ.get("DJANGO_DB_USER") or None,
        password=os.environ.get("DJANGO_DB_PASSWORD") or None,
        host=None if query else (host or None),
        port=int(os.environ["DJANGO_DB_PORT"]) if os.environ.get("DJANGO_DB_PORT") else None,
        database=name,
        query=query,
    )
    return DatabaseSessionService(db_url=url.render_as_string(hide_password=False))


_session_service = _make_session_service()
_runner = Runner(agent=root_agent, app_name=APP_NAME, session_service=_session_service)


@dataclass
class Answer:
    """A chat reply with the data sources it used and which specialist wrote it."""

    text: str
    sources: list[dict[str, Any]] = field(default_factory=list)
    agent: str | None = None  # specialist that wrote the answer; None when the coordinator answered


def _source_from_response(response: dict[str, Any]) -> dict[str, Any] | None:
    """Pull the data source and time range out of a successful tool response."""
    if not isinstance(response, dict) or not response.get("ok") or "data_source" not in response:
        return None
    source: dict[str, Any] = {"data_source": response["data_source"]}
    for key in ("time_range", "current_range", "previous_range"):
        if key in response:
            source[key] = response[key]
    return source


async def _ask(settings: Settings, user_id: str, session_id: str, message: str) -> Answer:
    """Send one message to the agent team and collect the final text and its sources."""
    if await _session_service.get_session(app_name=APP_NAME, user_id=user_id, session_id=session_id) is None:
        await _session_service.create_session(app_name=APP_NAME, user_id=user_id, session_id=session_id)
    content = types.Content(role="user", parts=[types.Part(text=message)])
    text_parts: list[str] = []
    sources: list[dict[str, Any]] = []
    answered_by: str | None = None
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
                    answered_by = event.author if event.author in SPECIALISTS else answered_by
    return Answer(text="".join(text_parts) or "No answer was produced.", sources=sources, agent=answered_by)


def ask(settings: Settings, user_id: str, session_id: str, message: str) -> Answer:
    """Blocking wrapper around _ask for use from Django views."""
    return asyncio.run(_ask(settings, user_id, session_id, message))
