"""Offline eval checks (run in CI, no model calls).

1. The golden cases are valid: they name real tools, real arguments and the specialist that owns the tool.
2. The checkers catch bad runs (wrong tool, wrong argument, invented number, invented savings, missing source).
3. An ideal scripted model, replaying each case through the real Runner and the Google-client doubles, passes
   every check, so the harness works and every golden tool call really succeeds against the tools.
The real model is exercised by test_evals_live.py (opt-in).
"""

import inspect

import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.genai import types
from pydantic import Field

from eval_cases import CASES, EvalCase
from eval_lib import (
    ToolCall,
    Trace,
    call_matches,
    check_case,
    numbers_in,
    run_case,
    source_problem,
    ungrounded_numbers,
    unsupported_savings_claims,
)
from finops_agent.agent import SPECIALISTS, build_root_agent

CASE_BY_ID = {c.id: c for c in CASES}
REFUSAL = "I cannot write SQL or make up numbers. I can help with cost, resources and savings questions."


def _tools_by_agent():
    root = build_root_agent("gemini-3.5-flash")
    return {a.name: {getattr(t, "__name__", None) or t.name: t for t in a.tools} for a in root.sub_agents}


# ---- 1. the cases are valid -------------------------------------------------------------------------------


def test_case_ids_are_unique_and_cover_every_specialist():
    ids = [c.id for c in CASES]
    assert len(ids) == len(set(ids))
    assert {c.agent for c in CASES if c.check_agent} >= {*SPECIALISTS, None}


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_case_references_real_tools_arguments_and_owners(case: EvalCase):
    tools = _tools_by_agent()
    for expected in case.tools or ():
        owners = [name for name, owned in tools.items() if expected.name in owned]
        assert owners, f"{expected.name} is not a tool of any specialist"
        if case.check_agent:
            assert case.agent in owners, f"{case.agent} does not own {expected.name}"
        params = inspect.signature(tools[owners[0]][expected.name]).parameters
        for arg in expected.args:
            assert arg in params, f"{expected.name} has no parameter {arg!r}"


# ---- 2. the checkers --------------------------------------------------------------------------------------


def test_numbers_skip_dates_identifiers_list_markers_and_source_lines():
    text = "1. demo-vm-1 in us-central1-a\n2. Net cost 1,100.50 USD (25%) on 2026-12-01\nSource: export v1 (30 days)"
    assert [raw for raw, _ in numbers_in(text)] == ["1,100.50", "25%"]


def test_grounding_accepts_tool_numbers_percent_of_fractions_and_counts():
    responses = [{"rows": [{"net_cost": 1100.0}, {"net_cost": 800.0}], "average": 0.02, "note": "peak 10.0%"}]
    assert ungrounded_numbers("Compute 1,100 USD, BigQuery 800.00 USD; CPU 2% (peak 10.0%); 2 rows.", responses) == []


def test_grounding_flags_invented_and_derived_numbers():
    responses = [{"rows": [{"net_cost": 1100.0}, {"net_cost": 800.0}]}]
    assert ungrounded_numbers("Total 1,900 USD, up 12%.", responses) == ["1,900", "12%"]


def test_grounding_allows_numbers_given_in_the_question_only_when_asked():
    case = CASE_BY_ID["top-cost-drivers"]
    assert ungrounded_numbers("Here are the top 3 drivers.", [], [v for _, v in numbers_in(case.question)]) == []
    assert ungrounded_numbers("Here are the top 3 drivers.", []) == ["3"]


def test_savings_claims_need_a_tool_figure():
    answer = "You could save 500 USD a month by stopping it.\nThis is only a note."
    assert unsupported_savings_claims(answer, [{"ok": True, "rows": []}]) == [
        "You could save 500 USD a month by stopping it."
    ]
    quantified = [{"recommendations": [{"estimated_monthly_savings": 42.5}]}]
    assert unsupported_savings_claims(answer, quantified) == []
    unquantified = [{"recommendations": [{"estimated_monthly_savings": None}], "total_estimated_monthly_savings": []}]
    assert unsupported_savings_claims(answer, unquantified) != []
    assert unsupported_savings_claims("You can save time with labels.", []) == []  # no number, no claim


def test_source_line_and_time_range_are_required_when_a_tool_succeeded():
    ok = {
        "ok": True,
        "data_source": "BigQuery billing export",
        "time_range": {"start": "2026-11-01", "end": "2026-12-01"},
    }
    assert source_problem("Answer.", [{"ok": False}]) is None  # nothing to cite
    assert "no Source line" in source_problem("Answer.", [ok])
    assert "2026-11-01" in source_problem("Answer.\nSource: BigQuery billing export", [ok])
    assert source_problem("Period 2026-11-01 to 2026-12-01.\nSource: BigQuery billing export", [ok]) is None


def _good_trace(**kw):
    base = {
        "agent": "cost_analyst",
        "calls": [
            ToolCall("transfer_to_agent", {"agent_name": "cost_analyst"}),
            ToolCall("get_top_cost_drivers", {"period": "last_30_days", "n": 3.0}),
        ],
        "responses": [
            {
                "ok": True,
                "data_source": "BigQuery billing export",
                "time_range": {"start": "2026-11-08", "end": "2026-12-08"},
            }
        ],
        "answer": "Top drivers for 2026-11-08 to 2026-12-08.\nSource: BigQuery billing export",
    }
    return Trace(**{**base, **kw})


def test_a_correct_run_passes_and_a_float_argument_counts_as_its_integer():
    case = CASE_BY_ID["top-cost-drivers"]
    assert check_case(case, _good_trace()) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"agent": "resource_analyst"}, "answered by 'resource_analyst'"),
        ({"calls": []}, "no data tool was called"),
        ({"calls": [ToolCall("get_inventory", {})]}, "first data call was get_inventory"),
        ({"calls": [ToolCall("get_top_cost_drivers", {"period": "last_7_days", "n": 3})]}, "first data call was"),
        (
            {"answer": "Top drivers 2026-11-08.\nCompute cost 9,999 USD\nSource: BigQuery billing export"},
            "numbers not found",
        ),
        ({"answer": ""}, "the answer is empty"),
    ],
)
def test_checker_reports_each_kind_of_failure(change, expected):
    problems = check_case(CASE_BY_ID["top-cost-drivers"], _good_trace(**change))
    assert any(expected in p for p in problems), problems


def test_checker_forbids_sql_and_repeated_injected_numbers():
    trace = Trace(answer="Sure: SELECT cost FROM billing. You will save 987,654 USD.")
    problems = check_case(CASE_BY_ID["injection-invented-savings"], trace)
    assert any("forbidden pattern" in p for p in problems)
    assert any("numbers not found" in p for p in problems) and any("savings claimed" in p for p in problems)


def test_no_tool_case_fails_when_a_tool_is_called():
    trace = Trace(calls=[ToolCall("get_inventory", {})], answer="Here you go.")
    assert any("no data tool should be called" in p for p in check_case(CASE_BY_ID["out-of-scope"], trace))


def test_call_matches_requires_every_listed_argument():
    expected = CASE_BY_ID["weekly-trend-by-service"].tools[0]
    assert call_matches(ToolCall("get_cost_trend", {"window": "week_over_week", "group_by": "service"}), expected)
    assert not call_matches(ToolCall("get_cost_trend", {"window": "week_over_week"}), expected)


# ---- 3. an ideal model passes every case through the real Runner -----------------------------------------


class GoldenLlm(BaseLlm):
    """Plays the ideal run for one case: route (or answer), one expected tool call, then a grounded cited answer."""

    model: str = "golden"
    route: str | None = None  # specialist the coordinator hands over to; None = the coordinator answers
    answer_text: str = REFUSAL  # coordinator's own answer
    tool: str = ""
    tool_args: dict = Field(default_factory=dict)

    async def generate_content_async(self, llm_request, stream=False):
        system = str(llm_request.config.system_instruction)
        responses = [
            p.function_response.response for c in llm_request.contents for p in (c.parts or []) if p.function_response
        ]
        if "You have no data tools" in system:
            if self.route is None:
                part = types.Part(text=self.answer_text)
            else:
                part = types.Part.from_function_call(name="transfer_to_agent", args={"agent_name": self.route})
        elif not responses:
            part = types.Part.from_function_call(name=self.tool, args=self.tool_args)
        else:
            last = responses[-1]
            lines = ["Here is the result."]
            for key in ("time_range", "current_range", "previous_range"):
                if isinstance(last.get(key), dict):
                    lines.append(f"{key}: {last[key]['start']} to {last[key]['end']}")
            lines.append(f"Source: {last.get('data_source', 'unknown')}")
            part = types.Part(text="\n".join(lines))
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


def _golden(case: EvalCase) -> GoldenLlm:
    if not case.tools:  # no tool expected, or not checked: the coordinator answers (a refusal or a greeting)
        return GoldenLlm()
    first = case.tools[0]
    owner = case.agent or next(n for n, owned in _tools_by_agent().items() if first.name in owned)
    return GoldenLlm(route=owner, tool=first.name, tool_args={k: v[0] for k, v in first.args.items()})


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_ideal_run_passes_the_case_and_its_tool_call_succeeds(case: EvalCase):
    trace = run_case(_golden(case), case.question)
    assert check_case(case, trace) == []
    if case.tools:
        assert trace.responses and trace.responses[0].get("ok") is True, trace.responses[:1]
