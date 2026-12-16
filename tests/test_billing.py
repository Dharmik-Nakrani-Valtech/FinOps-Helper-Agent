from datetime import date
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import BadRequest, Forbidden, NotFound

from finops_agent.tools import _runner, billing

TABLE = "demo-sandbox-0001.billing.gcp_billing_export_v1_test"


@pytest.fixture
def bq(monkeypatch):
    monkeypatch.setenv("FINOPS_CUSTOMER_PROJECT_ID", "demo-sandbox-0001")
    monkeypatch.setenv("FINOPS_CUSTOMER_SA_EMAIL", "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com")
    monkeypatch.setenv("FINOPS_BILLING_TABLE", TABLE)
    monkeypatch.setenv("FINOPS_MAX_BYTES_BILLED", "123456")
    monkeypatch.setattr(billing, "_today", lambda: date(2026, 10, 14))
    client = MagicMock()
    job = MagicMock()
    job.total_bytes_billed = 1000
    job.result.return_value = [
        {"group_key": "Compute Engine", "currency": "USD", "gross_cost": 10.0, "credits_total": -1.0, "net_cost": 9.0}
    ]
    client.query.return_value = job
    _runner.set_client(client)
    yield client
    _runner.set_client(None)


def _call(client):
    args, kwargs = client.query.call_args
    return args[0], kwargs["job_config"]


def test_summary_sql_is_parameterized_partitioned_and_capped(bq):
    out = billing.get_cost_summary("2026-09-01", "2026-09-30", "service")
    assert out["ok"] is True
    assert out["rows"][0]["net_cost"] == 9.0
    sql, cfg = _call(bq)
    assert "usage_start_time >= @start_ts" in sql and "usage_start_time < @end_ts" in sql
    assert "2026-09" not in sql  # values are never interpolated
    assert "{" not in sql  # all placeholders resolved
    assert cfg.maximum_bytes_billed == 123456
    assert {p.name for p in cfg.query_parameters} == {"start_ts", "end_ts", "row_limit"}
    assert "SUM(c.amount)" in sql  # net cost includes credits


def test_label_grouping_passes_key_as_parameter(bq):
    billing.get_cost_summary("2026-09-01", "2026-09-02", "label", label_key="team'; DROP TABLE x;--")
    sql, cfg = _call(bq)
    assert "DROP" not in sql
    assert any(p.name == "label_key" for p in cfg.query_parameters)


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"start_date": "bad", "end_date": "2026-09-02", "group_by": "service"}, "INVALID_PARAM"),
        ({"start_date": "2026-09-05", "end_date": "2026-09-02", "group_by": "service"}, "INVALID_PARAM"),
        ({"start_date": "2026-09-01", "end_date": "2027-01-01", "group_by": "service"}, "INVALID_PARAM"),
        ({"start_date": "2026-01-01", "end_date": "2026-09-01", "group_by": "service"}, "RANGE_TOO_LARGE"),
        ({"start_date": "2026-09-01", "end_date": "2026-09-02", "group_by": "1; DROP"}, "INVALID_PARAM"),
        ({"start_date": "2026-09-01", "end_date": "2026-09-02", "group_by": "label"}, "INVALID_PARAM"),
    ],
)
def test_summary_rejects_bad_params(bq, kwargs, code):
    out = billing.get_cost_summary(**kwargs)
    assert out["ok"] is False and out["error_code"] == code
    bq.query.assert_not_called()


@pytest.mark.parametrize("n", [0, 26, -1, "5", True])
def test_top_drivers_rejects_bad_n(bq, n):
    assert billing.get_top_cost_drivers("last_month", n)["error_code"] == "INVALID_PARAM"


def test_top_drivers_last_month_range_and_limit(bq):
    out = billing.get_top_cost_drivers("last_month", 5)
    assert out["time_range"] == {"start": "2026-09-01", "end": "2026-10-01"}
    _, cfg = _call(bq)
    assert next(p.value for p in cfg.query_parameters if p.name == "row_limit") == 6


def test_top_drivers_rejects_unknown_period(bq):
    assert billing.get_top_cost_drivers("forever", 5)["error_code"] == "INVALID_PARAM"


def test_trend_computes_change_and_handles_zero_previous(bq):
    bq.query.return_value.result.return_value = [
        {"group_key": "A", "currency": "USD", "current_cost": 150.0, "previous_cost": 100.0},
        {"group_key": "B", "currency": "USD", "current_cost": 10.0, "previous_cost": 0.0},
    ]
    out = billing.get_cost_trend("project", "week_over_week")
    assert out["rows"][0]["change"] == 50.0 and out["rows"][0]["change_pct"] == 50.0
    assert out["rows"][1]["change_pct"] is None
    assert out["current_range"] == {"start": "2026-10-07", "end": "2026-10-14"}
    assert out["previous_range"] == {"start": "2026-09-30", "end": "2026-10-07"}
    sql, cfg = _call(bq)
    assert "usage_start_time >= @prev_start" in sql
    assert cfg.maximum_bytes_billed == 123456


def test_trend_rejects_bad_window(bq):
    assert billing.get_cost_trend("service", "yearly")["error_code"] == "INVALID_PARAM"


def test_truncation_flag(bq):
    bq.query.return_value.result.return_value = [
        {"group_key": str(i), "currency": "USD", "gross_cost": 1, "credits_total": 0, "net_cost": 1} for i in range(6)
    ]
    out = billing.get_top_cost_drivers("last_7_days", 5)
    assert out["truncated"] is True and len(out["rows"]) == 5


def test_bigquery_error_becomes_error_object(bq):
    bq.query.side_effect = BadRequest("query exceeded bytes billed limit")
    out = billing.get_cost_summary("2026-09-01", "2026-09-02", "service")
    assert out["ok"] is False and out["error_code"] == "BYTE_CAP_EXCEEDED"


def test_audit_log_masks_project_and_records_metrics(bq, caplog):
    caplog.set_level("INFO", logger="finops.audit")
    billing.get_cost_summary("2026-09-01", "2026-09-02", "project")
    text = caplog.text
    assert "demo-sandbox-0001" not in text
    assert '"tool": "get_cost_summary"' in text and '"bytes_billed": 1000' in text and '"row_count": 1' in text


def test_audit_masks_billing_account_id_in_table_name():
    from finops_agent.audit import mask_text

    out = mask_text("demo-sandbox-0001.billing.gcp_billing_export_v1_AAAAAA_BBBBBB_CCCCCC")
    assert "AAAAAA" not in out and "demo-sandbox-0001" not in out and "gcp_billing_export_v1_***" in out


def test_ingestion_partition_filter_is_default(bq):
    billing.get_cost_summary("2026-09-01", "2026-09-30", "service")
    sql, _ = _call(bq)
    assert "_PARTITIONTIME >= TIMESTAMP_SUB(@start_ts, INTERVAL 1 DAY)" in sql and "_PARTITIONTIME IS NULL" in sql
    assert "usage_start_time >= @start_ts" in sql  # still filtered by usage time for correctness


def test_trend_partition_filter_uses_previous_window(bq):
    bq.query.return_value.result.return_value = [
        {"group_key": "A", "currency": "USD", "current_cost": 1.0, "previous_cost": 1.0}
    ]
    billing.get_cost_trend("service", "week_over_week")
    sql, _ = _call(bq)
    assert "_PARTITIONTIME >= TIMESTAMP_SUB(@prev_start, INTERVAL 1 DAY)" in sql


def test_field_partitioned_mode_omits_partitiontime(bq, monkeypatch):
    monkeypatch.setenv("FINOPS_PARTITION_MODE", "usage_start_time")
    billing.get_cost_summary("2026-09-01", "2026-09-30", "service")
    sql, _ = _call(bq)
    assert "_PARTITIONTIME" not in sql and "usage_start_time >= @start_ts" in sql


def test_invalid_partition_mode_rejected(monkeypatch):
    import pytest as _pytest

    from finops_agent.config import make_settings

    monkeypatch.setenv("FINOPS_PARTITION_MODE", "bogus")
    with _pytest.raises(ValueError):
        make_settings("demo-sandbox-0001", "", "demo-sandbox-0001.billing.tbl")


def test_agent_imports_without_customer_env(monkeypatch):
    """Cloud Run sets no per-customer variables; importing the agent must not require them."""
    import importlib

    for var in ("FINOPS_CUSTOMER_PROJECT_ID", "FINOPS_CUSTOMER_SA_EMAIL", "FINOPS_BILLING_TABLE"):
        monkeypatch.delenv(var, raising=False)
    import finops_agent.agent as agent_module

    importlib.reload(agent_module)
    assert agent_module.root_agent.name == "finops_helper"


def test_audit_masks_project_values_but_keeps_group_by_readable(caplog):
    from finops_agent.audit import log_tool_call

    caplog.set_level("INFO", logger="finops.audit")
    log_tool_call(tool="t", params={"project": "demo-sandbox-0001", "group_by": "service", "n": 5}, status="ok")
    assert "demo-sandbox-0001" not in caplog.text
    assert '"group_by": "service"' in caplog.text


# ---- failed BigQuery calls are explained specifically, with Google's reason and project IDs masked


def failing_summary(bq, exc):
    bq.query.side_effect = exc
    return billing.get_cost_summary("2026-09-01", "2026-09-02", "service")


def test_missing_table_is_reported_as_not_found(bq):
    out = failing_summary(bq, NotFound("Not found: Table demo-sandbox-0001:billing.tbl was not found in location EU"))
    assert out["error_code"] == "BIGQUERY_NOT_FOUND"
    assert "table name" in out["message"] and "was not found in location EU" in out["message"]


def test_missing_permission_names_the_roles_to_grant(bq):
    out = failing_summary(
        bq, Forbidden("Access Denied: Table demo-sandbox-0001:billing.tbl: Permission bigquery.tables.getData denied")
    )
    assert out["error_code"] == "BIGQUERY_FORBIDDEN"
    assert "bigquery.dataViewer" in out["message"] and "bigquery.jobUser" in out["message"]
    assert "bigquery.tables.getData denied" in out["message"]


def test_byte_cap_message_states_the_cap_and_how_to_raise_it(bq):
    out = failing_summary(bq, BadRequest("Query exceeded limit for bytes billed: 123456. 99999999 or higher required."))
    assert out["error_code"] == "BYTE_CAP_EXCEEDED"
    assert "-MaxBytesBilledGiB" in out["message"] and "shorter date range" in out["message"]
    assert "GiB" in out["message"]


def test_wrong_partition_mode_is_recognised(bq):
    out = failing_summary(bq, BadRequest("Unrecognized name: _PARTITIONTIME at [7:20]"))
    assert out["error_code"] == "PARTITION_MODE_MISMATCH" and "-PartitionMode usage_start_time" in out["message"]


def test_other_bigquery_errors_stay_generic_but_carry_googles_reason(bq):
    out = failing_summary(bq, BadRequest("Syntax error: unexpected keyword"))
    assert out["error_code"] == "BIGQUERY_ERROR" and "Syntax error: unexpected keyword" in out["message"]


def test_only_the_first_line_of_the_reason_is_included_and_project_ids_are_masked(bq):
    out = failing_summary(
        bq, NotFound("Not found: Table demo-sandbox-0001:billing.tbl" + chr(10) + "stack: secret detail")
    )
    assert "demo-sandbox-0001" not in out["message"] and "stack: secret detail" not in out["message"]
    assert "de***01:billing.tbl" in out["message"]


def test_the_reason_is_capped(bq):
    out = failing_summary(bq, BadRequest("x" * 2000))
    assert len(out["message"]) < 900


def test_audit_masks_the_colon_form_of_a_table_reference():
    from finops_agent.audit import mask_text

    assert mask_text("Not found: Table demo-sandbox-0001:billing.tbl") == "Not found: Table de***01:billing.tbl"
    assert mask_text("demo-sandbox-0001.billing.tbl") == "de***01.billing.tbl"


def test_permission_names_are_not_mistaken_for_project_ids():
    from finops_agent.audit import mask_text

    text = "Access Denied: Permission bigquery.tables.getData denied on compute.instances.list"
    assert mask_text(text) == text
    # a real table reference next to a permission name is still masked
    assert mask_text("Permission bigquery.tables.getData denied on demo-sandbox-0001.billing.tbl") == (
        "Permission bigquery.tables.getData denied on de***01.billing.tbl"
    )


# ---- explain_cost_change (drill-down of one group's change)

_DRILL_TOTALS = {"currency": "USD", "total_current": 300.0, "total_previous": 240.0}
_DRILL_ROWS = [
    {"group_key": "N1 Core", "current_cost": 240.0, "previous_cost": 180.0, **_DRILL_TOTALS},  # +60
    {"group_key": "PD Capacity", "current_cost": 40.0, "previous_cost": 30.0, **_DRILL_TOTALS},  # +10
    {"group_key": "Egress", "current_cost": 20.0, "previous_cost": 30.0, **_DRILL_TOTALS},  # -10
]


def test_explain_breaks_one_group_down_by_the_other_dimensions(bq):
    bq.query.return_value.result.return_value = [dict(r) for r in _DRILL_ROWS]
    out = billing.explain_cost_change("service", "Compute Engine")
    assert out["ok"] is True and out["group_by"] == "service" and out["group_value"] == "Compute Engine"
    assert [b["dimension"] for b in out["breakdowns"]] == ["sku", "project"]
    first = out["breakdowns"][0]
    assert (first["total_current"], first["total_previous"], first["total_change"]) == (300.0, 240.0, 60.0)
    assert [c["group_key"] for c in first["contributors"]] == ["N1 Core", "PD Capacity", "Egress"]
    assert [round(c["share_of_change_pct"], 1) for c in first["contributors"]] == [100.0, 16.7, -16.7]
    assert out["current_range"] == {"start": "2026-10-07", "end": "2026-10-14"}
    assert out["previous_range"] == {"start": "2026-09-30", "end": "2026-10-07"}
    assert out["facts"][0] == (
        "service 'Compute Engine' changed +60.00 USD in total; SKU 'N1 Core' contributed +60.00 USD "
        "(100% of the change)."
    )
    assert out["facts"][1].startswith("service 'Compute Engine' changed +60.00 USD in total; project 'N1 Core'")
    assert out["bytes_billed"] == 2000  # two queries at 1000 bytes each


def test_explain_sql_is_fixed_filtered_by_parameter_and_capped(bq):
    bq.query.return_value.result.return_value = [dict(r) for r in _DRILL_ROWS]
    billing.explain_cost_change("service", "x'; DROP TABLE t;--", "month_over_month")
    assert bq.query.call_count == 2
    first_sql, cfg = bq.query.call_args_list[0].args[0], bq.query.call_args_list[0].kwargs["job_config"]
    second_sql = bq.query.call_args_list[1].args[0]
    assert "sku.description AS group_key" in first_sql and "project.id" in second_sql
    for sql in (first_sql, second_sql):
        assert "service.description = @filter_value" in sql
        assert "OVER (PARTITION BY currency)" in sql
        assert "DROP" not in sql and "{" not in sql  # the value is a parameter; every placeholder resolved
        assert "_PARTITIONTIME >= TIMESTAMP_SUB(@prev_start, INTERVAL 1 DAY)" in sql
    params = {p.name: p.value for p in cfg.query_parameters}
    assert params["filter_value"] == "x'; DROP TABLE t;--"
    assert set(params) == {"cur_start", "cur_end", "prev_start", "prev_end", "filter_value", "row_limit"}
    assert cfg.maximum_bytes_billed == 123456


@pytest.mark.parametrize(
    "kwargs",
    [
        {"group_by": "label", "group_value": "x"},
        {"group_by": "service", "group_value": "x", "window": "yearly"},
        {"group_by": "service", "group_value": "   "},
        {"group_by": "service", "group_value": "a\nb"},
        {"group_by": "service", "group_value": "x" * 201},
        {"group_by": "service", "group_value": None},
    ],
)
def test_explain_rejects_bad_input_without_querying(bq, kwargs):
    assert billing.explain_cost_change(**kwargs)["error_code"] == "INVALID_PARAM"
    bq.query.assert_not_called()


def test_explain_with_no_cost_is_no_data(bq):
    bq.query.return_value.result.return_value = []
    out = billing.explain_cost_change("sku", "Nothing")
    assert out["ok"] is False and out["error_code"] == "NO_DATA"


def test_explain_with_no_net_change_has_no_share_and_no_fact(bq):
    rows = [{"group_key": "A", "current_cost": 5.0, "previous_cost": 5.0, "currency": "USD",
             "total_current": 5.0, "total_previous": 5.0}]  # fmt: skip
    bq.query.return_value.result.return_value = rows
    out = billing.explain_cost_change("project", "some-project-id")
    assert out["facts"] == [] and out["breakdowns"][0]["contributors"][0]["share_of_change_pct"] is None


def test_explain_keeps_currencies_apart_and_limits_contributors(bq):
    many = [
        {"group_key": f"k{i}", "current_cost": 10.0 + i, "previous_cost": 10.0, **_DRILL_TOTALS} for i in range(8)
    ]
    eur = {"group_key": "e", "current_cost": 9.0, "previous_cost": 1.0, "currency": "EUR",
           "total_current": 9.0, "total_previous": 1.0}  # fmt: skip
    bq.query.return_value.result.return_value = [*many, eur]
    out = billing.explain_cost_change("service", "Compute Engine")
    first_dim = [b for b in out["breakdowns"] if b["dimension"] == "sku"]
    assert sorted(b["currency"] for b in first_dim) == ["EUR", "USD"]
    usd = next(b for b in first_dim if b["currency"] == "USD")
    assert len(usd["contributors"]) == billing.EXPLAIN_TOP
    assert next(b for b in first_dim if b["currency"] == "EUR")["total_change"] == 8.0


def test_explain_audit_masks_a_project_value_but_not_a_service_name(bq, caplog):
    caplog.set_level("INFO", logger="finops.audit")
    bq.query.return_value.result.return_value = [dict(r) for r in _DRILL_ROWS]
    billing.explain_cost_change("project", "demo-sandbox-0001")
    assert "demo-sandbox-0001" not in caplog.text and "de***01" in caplog.text
    caplog.clear()
    billing.explain_cost_change("service", "Compute Engine")
    assert "Compute Engine" in caplog.text


def test_explain_bigquery_error_becomes_error_object(bq):
    bq.query.side_effect = BadRequest("query exceeded bytes billed limit")
    out = billing.explain_cost_change("service", "Compute Engine")
    assert out["ok"] is False and out["error_code"] == "BYTE_CAP_EXCEEDED"
