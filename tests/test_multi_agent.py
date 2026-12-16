"""The coordinator + specialists flow, run through the real ADK Runner with a scripted model (no Gemini calls)."""

import asyncio

from chat import agent_client
from google.adk.models import BaseLlm, LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import Field

from fakes import installed_fakes
from finops_agent.agent import ROOT_NAME, SPECIALISTS, build_root_agent
from finops_agent.config import make_settings


class ScriptedLlm(BaseLlm):
    """One model shared by every agent. It tells them apart by their system instruction and plays a fixed script:
    the coordinator transfers to `route` (or greets when route is None); a specialist calls `tool` once, then
    answers citing the tool result's data_source."""

    model: str = "scripted"
    route: str | None = None
    tool: str = ""
    tool_args: dict = Field(default_factory=dict)
    seen: list = Field(default_factory=list)  # (agent kind, tools offered) per model call

    async def generate_content_async(self, llm_request, stream=False):
        system = str(llm_request.config.system_instruction)
        is_coordinator = "You have no data tools" in system
        offered = sorted((llm_request.tools_dict or {}).keys())
        self.seen.append(("coordinator" if is_coordinator else "specialist", offered))
        responses = [
            p.function_response.response for c in llm_request.contents for p in (c.parts or []) if p.function_response
        ]
        if is_coordinator:
            if self.route is None:
                part = types.Part(text="I can help with cost, resources and savings. What do you want to know?")
            else:
                part = types.Part.from_function_call(name="transfer_to_agent", args={"agent_name": self.route})
        elif not responses:
            part = types.Part.from_function_call(name=self.tool, args=self.tool_args)
        else:
            part = types.Part(text=f"Here is the answer.\nSource: {responses[-1].get('data_source', 'unknown')}")
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


def run_question(monkeypatch, llm: ScriptedLlm, question: str = "q"):
    sessions = InMemorySessionService()
    runner = Runner(agent=build_root_agent(llm), app_name=agent_client.APP_NAME, session_service=sessions)
    monkeypatch.setattr(agent_client, "_runner", runner)
    monkeypatch.setattr(agent_client, "_session_service", sessions)
    settings = make_settings(
        "demo-sandbox-0001",
        "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com",
        "demo-sandbox-0001.billing.gcp_billing_export_v1_x",
        locations=("us-central1-a",),
    )
    with installed_fakes():
        return asyncio.run(agent_client._ask(settings, "user-1", "session-1", question))


def test_cost_question_goes_to_cost_analyst(monkeypatch):
    llm = ScriptedLlm(route="cost_analyst", tool="get_top_cost_drivers", tool_args={"period": "last_30_days", "n": 3})
    answer = run_question(monkeypatch, llm, "Top 3 cost drivers last 30 days?")
    assert answer.agent == "cost_analyst"
    assert "Source:" in answer.text and "BigQuery billing export" in answer.text
    assert [s["data_source"].startswith("BigQuery billing export") for s in answer.sources] == [True]
    assert answer.sources[0]["time_range"]["start"] < answer.sources[0]["time_range"]["end"]


def test_inventory_question_goes_to_resource_analyst(monkeypatch):
    llm = ScriptedLlm(route="resource_analyst", tool="get_inventory")
    answer = run_question(monkeypatch, llm, "What resources do I have?")
    assert answer.agent == "resource_analyst"
    assert any("Cloud Asset Inventory" in s["data_source"] for s in answer.sources)


def test_metrics_question_goes_to_resource_analyst(monkeypatch):
    llm = ScriptedLlm(route="resource_analyst", tool="get_resource_metrics", tool_args={"metric": "vm_cpu"})
    answer = run_question(monkeypatch, llm)
    assert answer.agent == "resource_analyst"
    assert any("Cloud Monitoring" in s["data_source"] for s in answer.sources)


def test_savings_question_goes_to_optimization_advisor(monkeypatch):
    llm = ScriptedLlm(route="optimization_advisor", tool="list_idle_resources")
    answer = run_question(monkeypatch, llm, "Show idle resources and savings")
    assert answer.agent == "optimization_advisor"
    assert any("Recommender API" in s["data_source"] for s in answer.sources)


def test_coordinator_answers_greetings_itself_with_no_tools_or_sources(monkeypatch):
    llm = ScriptedLlm(route=None)
    answer = run_question(monkeypatch, llm, "hi, what can you do?")
    assert answer.agent is None and answer.sources == []
    assert "cost, resources and savings" in answer.text
    assert llm.seen == [("coordinator", ["transfer_to_agent"])]  # only ADK's hand-off tool, no data tools


def test_only_the_owning_specialist_sees_its_tools(monkeypatch):
    llm = ScriptedLlm(
        route="cost_analyst",
        tool="get_cost_summary",
        tool_args={"start_date": "2026-10-01", "end_date": "2026-10-02", "group_by": "service"},
    )
    run_question(monkeypatch, llm)
    kinds = [k for k, _ in llm.seen]
    assert kinds[0] == "coordinator" and set(kinds[1:]) == {"specialist"}
    specialist_tools = {t for k, tools in llm.seen if k == "specialist" for t in tools}
    assert {"get_cost_summary", "get_top_cost_drivers", "get_cost_trend"} <= specialist_tools
    assert not specialist_tools & {"get_inventory", "list_idle_resources", "get_resource_metrics"}


def test_team_structure_covers_every_tool_exactly_once():
    root = build_root_agent("gemini-3.5-flash")
    assert root.name == ROOT_NAME and root.tools == []
    assert tuple(a.name for a in root.sub_agents) == SPECIALISTS
    names = [t.__name__ if callable(t) else t.name for a in root.sub_agents for t in a.tools]
    assert sorted(names) == sorted(
        [
            "get_cost_summary",
            "get_top_cost_drivers",
            "get_cost_trend",
            "explain_cost_change",
            "forecast_month_end",
            "get_inventory",
            "find_resources",
            "get_resource_metrics",
            "list_all_recommendations",
            "list_idle_resources",
            "list_recommendations",
            "run_finops_checks",
        ]
    )
    for agent in root.sub_agents:
        assert "Source" in agent.instruction  # every specialist must cite sources
        assert "transfer" in agent.instruction.lower()


def test_unknown_agent_author_is_not_reported_as_specialist(monkeypatch):
    llm = ScriptedLlm(route=None)
    assert run_question(monkeypatch, llm).agent not in SPECIALISTS
