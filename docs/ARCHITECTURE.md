# Architecture

```
Browser -> Django (login, CSRF, rate limits)
             |-- /api/dashboard/*, /api/recommendations  -> tools called directly (no LLM)
             '-- /api/chat -> coordinator agent (Gemini, no data tools) --transfer_to_agent-->
                                         |
        +----------------------+------------------------+
        v                      v                        v
  cost_analyst           resource_analyst        optimization_advisor
  get_cost_summary       get_inventory           list_idle_resources
  get_top_cost_drivers   find_resources          list_recommendations
  get_cost_trend         get_resource_metrics    (Recommender API; savings
  (BigQuery, fixed SQL,  (Cloud Asset, Cloud      from the API only)
   byte cap)              Monitoring)
   \______________ impersonated, read-only credentials ______________/
                                         |
      platform SA --(tokenCreator)--> customer read-only SA (per customer, Terraform)
```

The dashboard tabs (Overview, Recommendations, Resources, Metrics) call the same tools directly with no model. Only the chat uses a model: the coordinator routes each question to one specialist, which calls its own tools and answers with a Source line. A specialist can hand a part of a question it does not own to another specialist. Hand-off (ADK `sub_agents`) is used, not agents-as-tools, because tool results from inside a specialist then reach the web layer and become the answer's `sources`. The web layer also returns `agent`, the specialist that answered, and the chat shows it. There is no demo or fake mode.

## Key decisions
- **No keys anywhere.** The platform SA impersonates a per-customer read-only SA (`google.auth.impersonated_credentials`, explicit scopes, 900s token). GitHub reaches Artifact Registry through Workload Identity Federation restricted to one repo and one ref.
- **LLM never writes SQL.** Three templates (cost summary, cost trend, connectivity check) in `agent/finops_agent/sql/`. Values are query parameters; only the validated table name and a fixed set of group expressions are substituted. Every query has a `usage_start_time` filter and `maximum_bytes_billed`.
- **Errors are values.** Tools return `ToolError` objects so the agent can explain them.
- **Audit.** Each tool call logs tool, params, row count, bytes billed and latency to the `finops.audit` logger with project IDs masked. Results carry `data_source` and the time range, and the web layer returns them as `sources`.
- **Least privilege.** Customer SA: dataset-level `bigquery.dataViewer`, `jobUser`, `cloudasset.viewer`, recommender viewer, `monitoring.viewer`. Platform SA: Vertex AI user, log writer, and read access to its own secret. CI publisher: `artifactregistry.writer` on one repo.
- **Per-request customer config** via a context variable (`use_settings`), so one deployment serves multiple onboarded customers.

## Data sources
BigQuery standard usage cost export (not retroactive), Recommender API, Cloud Asset Inventory, Cloud Monitoring.
