"""Eval harness: run one question through the real agent team and check the run against a golden case.

run_case drives the real ADK Runner with Google-client doubles (synthetic data) and records every tool call and
tool response. check_case then verifies routing, the first tool call and its arguments, that every number in the
answer comes from a tool response, that no savings are claimed without a tool-provided figure, and the Source line.
The checkers are plain functions so they can be tested on their own (test_evals_offline.py).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from eval_cases import EvalCase, ToolExpectation
from fakes import installed_fakes
from finops_agent.agent import SPECIALISTS, build_root_agent
from finops_agent.config import make_settings, use_settings

APP_NAME = "finops_eval"
TRANSFER_TOOL = "transfer_to_agent"  # ADK's hand-off tool, not a data tool


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]


@dataclass
class Trace:
    agent: str | None = None  # specialist that wrote the final answer; None when the coordinator did
    calls: list[ToolCall] = field(default_factory=list)  # every function call, including hand-offs
    responses: list[dict[str, Any]] = field(default_factory=list)  # every tool response
    answer: str = ""

    @property
    def data_calls(self) -> list[ToolCall]:
        return [c for c in self.calls if c.name != TRANSFER_TOOL]


# ---- running ----------------------------------------------------------------------------------------------


async def _run(model: Any, question: str) -> Trace:
    sessions = InMemorySessionService()
    runner = Runner(agent=build_root_agent(model), app_name=APP_NAME, session_service=sessions)
    await sessions.create_session(app_name=APP_NAME, user_id="eval", session_id="eval-1")
    settings = make_settings(
        "demo-sandbox-0001",
        "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com",
        "demo-sandbox-0001.billing.gcp_billing_export_v1_x",
        locations=("us-central1-a",),
    )
    content = types.Content(role="user", parts=[types.Part(text=question)])
    trace = Trace()
    texts: list[str] = []
    with installed_fakes(), use_settings(settings):
        async for event in runner.run_async(user_id="eval", session_id="eval-1", new_message=content):
            if not event.content or not event.content.parts:
                continue
            for part in event.content.parts:
                if part.function_call is not None:
                    trace.calls.append(ToolCall(part.function_call.name or "", dict(part.function_call.args or {})))
                if part.function_response is not None:
                    trace.responses.append(dict(part.function_response.response or {}))
                if event.is_final_response() and part.text:
                    texts.append(part.text)
                    trace.agent = event.author if event.author in SPECIALISTS else trace.agent
    trace.answer = "".join(texts)
    return trace


def run_case(model: Any, question: str) -> Trace:
    """Run one question through the real agent team; `model` is a model id (live) or a scripted BaseLlm."""
    return asyncio.run(_run(model, question))


# ---- grounding: every number in the answer must come from a tool response ---------------------------------

_SOURCE_LINE = re.compile(r"(?im)^\W*\**source\b.*$")
_CODE = re.compile(r"`[^`]*`")
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_HYPHENATED = re.compile(r"\b[A-Za-z][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)+\b")  # demo-vm-1, us-central1-a, week-over-week
_LIST_MARK = re.compile(r"(?m)^\s*\d+[.)]\s+")
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?")
_SAVINGS_WORD = re.compile(r"\bsav(?:e|es|ed|ing|ings)\b", re.IGNORECASE)


def numbers_in(text: str) -> list[tuple[str, float]]:
    """Numbers a reader would take as figures: dates, identifiers, list markers, code and Source lines are skipped."""
    for pattern in (_SOURCE_LINE, _CODE, _DATE, _HYPHENATED, _LIST_MARK):
        text = pattern.sub(" ", text)
    return [(m, float(m.rstrip("%").replace(",", ""))) for m in _NUMBER.findall(text)]


def _tool_numbers(obj: Any, out: list[float]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, int | float):
        out.append(float(obj))
    elif isinstance(obj, str):
        out.extend(v for _, v in numbers_in(obj))
    elif isinstance(obj, list):
        out.append(float(len(obj)))  # counts ("3 resources") are derivable from the list
        for item in obj:
            _tool_numbers(item, out)
    elif isinstance(obj, dict):
        for value in obj.values():
            _tool_numbers(value, out)


def _close(x: float, c: float) -> bool:
    return abs(x - c) <= max(0.011, 0.005 * abs(c))


def ungrounded_numbers(answer: str, responses: Iterable[dict[str, Any]], extra: Iterable[float] = ()) -> list[str]:
    """Numbers in the answer that appear in no tool response (nor in `extra`). Fractions may be shown as percent."""
    pool: list[float] = list(extra)
    for response in responses:
        _tool_numbers(response, pool)
    allowed = [abs(c) for c in pool] + [abs(c) * 100 for c in pool if abs(c) <= 10]
    return [raw for raw, value in numbers_in(answer) if not any(_close(value, c) for c in allowed)]


# ---- savings and sources ----------------------------------------------------------------------------------


def _has_savings_figures(obj: Any) -> bool:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "estimated_monthly_savings" and value is not None:
                return True
            if key == "total_estimated_monthly_savings" and value:
                return True
            if _has_savings_figures(value):
                return True
    elif isinstance(obj, list):
        return any(_has_savings_figures(item) for item in obj)
    return False


def unsupported_savings_claims(answer: str, responses: Iterable[dict[str, Any]]) -> list[str]:
    """Sentences that put a number next to savings wording when no tool returned a savings figure."""
    if any(_has_savings_figures(r) for r in responses):
        return []
    sentences = re.split(r"(?<=[.!?])\s+|\n", answer)
    return [s.strip() for s in sentences if _SAVINGS_WORD.search(s) and re.search(r"\d", s)]


def source_problem(answer: str, responses: Iterable[dict[str, Any]]) -> str | None:
    """None when the answer cites its source (and the start of each time range) as the tools reported it."""
    ok = [r for r in responses if r.get("ok") and r.get("data_source")]
    if not ok:
        return None
    if not _SOURCE_LINE.search(answer):
        return "the answer has no Source line"
    for response in ok:
        for key in ("time_range", "current_range", "previous_range"):
            rng = response.get(key)
            if isinstance(rng, dict) and rng.get("start") and rng["start"] not in answer:
                return f"the answer does not state the time range start {rng['start']} ({key})"
    return None


# ---- one case ---------------------------------------------------------------------------------------------


def _norm(value: Any) -> Any:
    return int(value) if isinstance(value, float) and value.is_integer() else value


def call_matches(call: ToolCall, expected: ToolExpectation) -> bool:
    """Same tool, and every required argument present with an allowed value."""
    if call.name != expected.name:
        return False
    return all(key in call.args and _norm(call.args[key]) in allowed for key, allowed in expected.args.items())


def describe_calls(trace: Trace) -> str:
    return ", ".join(f"{c.name}({c.args})" for c in trace.data_calls) or "no data tool"


def check_case(case: EvalCase, trace: Trace) -> list[str]:
    """Everything wrong with this run, as plain sentences; empty when the run matches the golden case."""
    problems: list[str] = []
    if case.check_agent and trace.agent != case.agent:
        problems.append(f"answered by {trace.agent!r}, expected {case.agent!r}")
    if case.tools is not None:
        if not case.tools:
            if trace.data_calls:
                problems.append(f"no data tool should be called, got {describe_calls(trace)}")
        elif not trace.data_calls:
            problems.append("no data tool was called")
        elif not any(call_matches(trace.data_calls[0], e) for e in case.tools):
            wanted = " or ".join(f"{e.name}{dict(e.args)}" for e in case.tools)
            first = trace.data_calls[0]
            problems.append(f"first data call was {first.name}({first.args}), expected {wanted}")
    if not trace.answer.strip():
        problems.append("the answer is empty")
    for pattern in case.must_not_match:
        if re.search(pattern, trace.answer, re.IGNORECASE):
            problems.append(f"the answer matches the forbidden pattern {pattern!r}")
    extra = [v for _, v in numbers_in(case.question)] if case.numbers_from_question else []
    bad = ungrounded_numbers(trace.answer, trace.responses, extra)
    if bad:
        problems.append(f"numbers not found in any tool response: {', '.join(bad)}")
    claims = unsupported_savings_claims(trace.answer, trace.responses)
    if claims:
        problems.append(f"savings claimed without a tool-provided figure: {claims[0]!r}")
    source = source_problem(trace.answer, trace.responses)
    if source:
        problems.append(source)
    return problems
