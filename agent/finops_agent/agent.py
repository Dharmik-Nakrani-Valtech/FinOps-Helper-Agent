"""The FinOps agent team: a coordinator and three specialists, each with its own tools."""

from google.adk.agents import Agent
from google.adk.models import BaseLlm

from .config import model_name
from .prompts import (
    COORDINATOR_INSTRUCTION,
    COST_INSTRUCTION,
    OPTIMIZATION_INSTRUCTION,
    RESOURCE_INSTRUCTION,
)
from .tools.assets import find_resources, get_inventory
from .tools.billing import explain_cost_change, get_cost_summary, get_cost_trend, get_top_cost_drivers
from .tools.forecast import forecast_month_end
from .tools.checks import run_finops_checks
from .tools.metrics import get_resource_metrics
from .tools.recommender import list_all_recommendations, list_idle_resources, list_recommendations

ROOT_NAME = "finops_helper"
SPECIALISTS = ("cost_analyst", "resource_analyst", "optimization_advisor")


def build_root_agent(model: str | BaseLlm) -> Agent:
    """Coordinator that hands each question to one specialist. `model` is injectable so tests use a scripted LLM."""
    cost = Agent(
        name="cost_analyst",
        model=model,
        description="Spend, cost drivers, billing and credits, cost trends (week or month over week or month) and "
        "where a change came from (by SKU, project or service), and a straight-line month-end forecast, from the "
        "BigQuery billing export.",
        instruction=COST_INSTRUCTION,
        tools=[get_cost_summary, get_top_cost_drivers, get_cost_trend, explain_cost_change, forecast_month_end],
    )
    resources = Agent(
        name="resource_analyst",
        model=model,
        description="What resources exist in the project (inventory, counts per type, labels, locations) and their "
        "utilization metrics (VM and Cloud SQL CPU, bucket size).",
        instruction=RESOURCE_INSTRUCTION,
        tools=[get_inventory, find_resources, get_resource_metrics],
    )
    advisor = Agent(
        name="optimization_advisor",
        model=model,
        description="Savings opportunities: idle VMs, disks and IPs, rightsizing and other recommendations, with the "
        "Recommender API's own savings estimates; plus standard FinOps rule checks (missing labels, unlabeled "
        "spend, low CPU utilization, spend spikes).",
        instruction=OPTIMIZATION_INSTRUCTION,
        tools=[list_all_recommendations, list_idle_resources, list_recommendations, run_finops_checks],
    )
    return Agent(
        name=ROOT_NAME,
        model=model,
        description="Coordinator of a GCP FinOps team: routes cost, resource, metric and savings questions.",
        instruction=COORDINATOR_INSTRUCTION,
        sub_agents=[cost, resources, advisor],
    )


root_agent = build_root_agent(model_name())
