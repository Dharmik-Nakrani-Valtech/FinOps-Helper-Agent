from google.adk.agents import Agent

from .config import model_name
from .prompts import INSTRUCTION
from .tools.assets import find_resources, get_inventory
from .tools.billing import get_cost_summary, get_cost_trend, get_top_cost_drivers
from .tools.metrics import get_resource_metrics
from .tools.recommender import list_idle_resources, list_recommendations

root_agent = Agent(
    name="finops_helper",
    model=model_name(),
    description="Answers GCP cost questions from billing export, Recommender, Asset Inventory and Monitoring data.",
    instruction=INSTRUCTION,
    tools=[
        get_cost_summary,
        get_top_cost_drivers,
        get_cost_trend,
        list_recommendations,
        list_idle_resources,
        find_resources,
        get_inventory,
        get_resource_metrics,
    ],
)
