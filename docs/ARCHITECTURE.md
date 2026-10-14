# Architecture

```
Browser -> Django (login, CSRF, rate limits) -> DRF /api/onboard, /api/chat
                                         |
                                         v
                              ADK agent (Gemini) -- tools only, no SQL authoring
                                         |
        +--------------------------------+---------------------------------+
        v                                v                                 v
 billing tools (BigQuery)      recommender tools                  asset tool (Cloud Asset)
 fixed SQL templates,          Recommender API; savings           searchAllResources,
 parameters, partition         copied from API cost               validated label filters
 filter, byte cap              projection only
        \________________ impersonated, read-only credentials ______________/
                                         |
              platform SA --(tokenCreator)--> customer read-only SA (per customer, Terraform)
```

## Key decisions
- **No keys anywhere.** The platform SA impersonates a per-customer read-only SA (`google.auth.impersonated_credentials`, explicit scopes, 900s token). GitHub reaches Artifact Registry through Workload Identity Federation restricted to one repo and one ref.
- **LLM never writes SQL.** Two templates in `agent/finops_agent/sql/`. Values are query parameters; only the validated table name and a fixed set of group expressions are substituted. Every query has a `usage_start_time` filter and `maximum_bytes_billed`.
- **Errors are values.** Tools return `ToolError` objects so the agent can explain them.
- **Audit.** Each tool call logs tool, params, row count, bytes billed and latency to the `finops.audit` logger with project IDs masked. Results carry `data_source` and the time range, and the web layer returns them as `sources`.
- **Least privilege.** Customer SA: dataset-level `bigquery.dataViewer`, `jobUser`, `cloudasset.viewer`, recommender viewer, `monitoring.viewer`. Platform SA: Vertex AI user, log writer, and read access to its own secret. CI publisher: `artifactregistry.writer` on one repo.
- **Per-request customer config** via a context variable (`use_settings`), so one deployment serves multiple onboarded customers.

## Data sources
BigQuery standard usage cost export (not retroactive), Recommender API, Cloud Asset Inventory.
