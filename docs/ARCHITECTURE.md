# Architecture

```
Browser -> Django (login, CSRF, rate limits)
             |-- /api/dashboard/*, /api/recommendations  -> tools called directly (no LLM)
             '-- /api/chat -> ADK agent (Gemini) -- same tools, no SQL authoring
                                         |
   +-------------+-------------+-------------+
   v             v             v             v
 billing       recommender   asset tools   metrics tool
 (BigQuery)    (Recommender  find_resources get_resource_metrics
 fixed SQL,    API; savings  get_inventory  (Cloud Monitoring,
 byte cap      from API      (Cloud Asset)  daily aligned)
               only)
   \______________ impersonated, read-only credentials ______________/
                                         |
      platform SA --(tokenCreator)--> customer read-only SA (per customer, Terraform)
```

The dashboard tabs (Overview, Recommendations, Resources, Metrics) and the chat share the same tools; only the chat uses a model. There is no demo or fake mode.

## Key decisions
- **No keys anywhere.** The platform SA impersonates a per-customer read-only SA (`google.auth.impersonated_credentials`, explicit scopes, 900s token). GitHub reaches Artifact Registry through Workload Identity Federation restricted to one repo and one ref.
- **LLM never writes SQL.** Three templates (cost summary, cost trend, connectivity check) in `agent/finops_agent/sql/`. Values are query parameters; only the validated table name and a fixed set of group expressions are substituted. Every query has a `usage_start_time` filter and `maximum_bytes_billed`.
- **Errors are values.** Tools return `ToolError` objects so the agent can explain them.
- **Audit.** Each tool call logs tool, params, row count, bytes billed and latency to the `finops.audit` logger with project IDs masked. Results carry `data_source` and the time range, and the web layer returns them as `sources`.
- **Least privilege.** Customer SA: dataset-level `bigquery.dataViewer`, `jobUser`, `cloudasset.viewer`, recommender viewer, `monitoring.viewer`. Platform SA: Vertex AI user, log writer, and read access to its own secret. CI publisher: `artifactregistry.writer` on one repo.
- **Per-request customer config** via a context variable (`use_settings`), so one deployment serves multiple onboarded customers.

## Data sources
BigQuery standard usage cost export (not retroactive), Recommender API, Cloud Asset Inventory, Cloud Monitoring.
