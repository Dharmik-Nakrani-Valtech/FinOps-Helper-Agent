from google.adk.agents import Agent

from .config import load_settings
from .prompts import INSTRUCTION
from .tools.assets import find_resources
from .tools.billing import get_cost_summary, get_cost_trend, get_top_cost_drivers
from .tools.recommender import list_idle_resources, list_recommendations

root_agent = Agent(
    name="finops_helper",
    model=load_settings().model,
    description="Answers GCP cost questions from BigQuery billing export, Recommender and Asset Inventory data.",
    instruction=INSTRUCTION,
    tools=[
        get_cost_summary,
        get_top_cost_drivers,
        get_cost_trend,
        list_recommendations,
        list_idle_resources,
        find_resources,
    ],
)
