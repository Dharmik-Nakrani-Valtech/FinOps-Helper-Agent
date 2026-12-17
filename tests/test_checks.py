"""Standard FinOps rule checks: pure rules on synthetic tool results, plus the tool over the Google-client doubles."""

import pytest

from fakes import installed_fakes
from finops_agent import rules
from finops_agent.tools import checks

_THRESHOLD_VARS = (
    "FINOPS_REQUIRED_LABELS",
    "FINOPS_UTIL_DAYS",
    "FINOPS_IDLE_AVG_CPU",
    "FINOPS_IDLE_PEAK_CPU",
    "FINOPS_UNLABELED_SPEND_PCT",
    "FINOPS_SPIKE_PCT",
    "FINOPS_CONCENTRATION_PCT",
    "FINOPS_CREDITS_PCT",
    "FINOPS_ANOMALY_SCORE",
    "FINOPS_MIN_AMOUNT",
)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("FINOPS_CUSTOMER_PROJECT_ID", "demo-sandbox-0001")
    monkeypatch.setenv("FINOPS_CUSTOMER_SA_EMAIL", "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com")
    monkeypatch.setenv("FINOPS_BILLING_TABLE", "demo-sandbox-0001.billing.tbl")
    for name in _THRESHOLD_VARS:
        monkeypatch.delenv(name, raising=False)
    with installed_fakes():
        yield monkeypatch


def _rule_ids(out):
    return [f["rule_id"] for f in out["findings"]]


# ---- pure rules -------------------------------------------------------------------------------------------


def _summary(rows, truncated=False):
    return {
        "data_source": "BigQuery billing export (test)",
        "time_range": {"start": "2026-11-01", "end": "2026-12-01"},
        "truncated": truncated,
        "rows": [{"group_key": k, "currency": c, "net_cost": n} for k, c, n in rows],
    }


def test_unlabeled_spend_flags_share_above_threshold():
    s = _summary([("team-a", "USD", 600.0), ("(unlabeled)", "USD", 400.0)])
    [f] = rules.check_unlabeled_spend("owner", s, 20.0, 50.0)
    assert f.rule_id == "LBL-002" and f.confidence == "high"
    assert "400.00 USD of 1,000.00 USD" in f.evidence[0] and "40.0%" in f.evidence[0]


def test_unlabeled_spend_below_share_or_materiality_is_not_flagged():
    low_share = _summary([("a", "USD", 900.0), ("(unlabeled)", "USD", 100.0)])
    immaterial = _summary([("a", "USD", 10.0), ("(unlabeled)", "USD", 40.0)])
    assert rules.check_unlabeled_spend("owner", low_share, 20, 50) == []
    assert rules.check_unlabeled_spend("owner", immaterial, 20, 50) == []


def test_unlabeled_spend_is_per_currency_and_truncation_lowers_confidence():
    s = _summary([("a", "USD", 100.0), ("(unlabeled)", "EUR", 500.0), ("b", "EUR", 100.0)], truncated=True)
    [f] = rules.check_unlabeled_spend("owner", s, 20.0, 50.0)
    assert "EUR" in f.evidence[0] and "USD" not in f.evidence[0]
    assert f.confidence == "low" and "partial" in f.evidence[-1]


def _metrics(rows):
    return {
        "data_source": "Cloud Monitoring (test)",
        "time_range": {"start": "2026-11-24", "end": "2026-12-08"},
        "resources": [{"name": n, "average": a, "peak": p, "days_with_data": d} for n, a, p, d in rows],
    }


def test_low_utilization_needs_low_average_and_low_peak_and_enough_history():
    t = rules.Thresholds()
    m = _metrics(
        [
            ("idle", 0.02, 0.10, 14),
            ("spiky", 0.02, 0.90, 14),  # low average but a real peak
            ("busy", 0.40, 0.80, 14),
            ("new", 0.01, 0.02, 2),  # too little history
        ]
    )
    out = rules.check_low_utilization("UTIL-001", "VM", m, t, min_days=7)
    assert [f.resource for f in out] == ["idle"]
    assert "2.0%" in out[0].evidence[0] and "10.0%" in out[0].evidence[0]


def test_cloudsql_name_hides_the_project_prefix():
    m = _metrics([("demo-sandbox-0001:db-1", 0.01, 0.02, 14)])
    [f] = rules.check_low_utilization("UTIL-002", "Cloud SQL", m, rules.Thresholds(), min_days=7)
    assert f.resource == "db-1" and "demo-sandbox-0001" not in f.title


def _trend(rows):
    return {
        "data_source": "BigQuery billing export (test)",
        "current_range": {"start": "2026-12-01", "end": "2026-12-08"},
        "previous_range": {"start": "2026-11-24", "end": "2026-12-01"},
        "rows": [{"group_key": k, "currency": "USD", "current_cost": c, "previous_cost": p} for k, c, p in rows],
    }


def test_spend_spike_needs_percentage_and_material_amount():
    t = _trend(
        [
            ("big-jump", 300.0, 100.0),  # +200%, +200
            ("small-jump", 9.0, 3.0),  # +200% but immaterial
            ("slow-growth", 110.0, 100.0),  # material? no: +10 under 50
            ("new", 80.0, 0.0),  # new material spend
            ("down", 50.0, 200.0),
        ]
    )
    out = rules.check_spend_spikes(t, 30.0, 50.0)
    assert [f.resource for f in out] == ["big-jump", "new"]
    assert out[0].severity == "medium" and out[1].severity == "low"


def test_missing_labels_groups_by_type_and_ignores_unsupported_types():
    inv = {
        "data_source": "Cloud Asset Inventory (test)",
        "truncated": True,
        "resources": [
            {"asset_type": "compute.googleapis.com/Instance", "display_name": "a", "labels": {"owner": "x"}},
            {"asset_type": "compute.googleapis.com/Instance", "display_name": "b", "labels": {}},
            {"asset_type": "iam.googleapis.com/ServiceAccount", "display_name": "sa", "labels": {}},
        ],
    }
    [f] = rules.check_missing_labels(inv, ("owner", "environment"))
    assert f.title == "2 of 2 Instance resources lack required labels"
    assert "a (missing environment)" in f.evidence[1] and "b (missing owner, environment)" in f.evidence[1]
    assert f.confidence == "medium"  # the inventory was capped
    assert rules.check_missing_labels(inv, ()) == []


# ---- thresholds -------------------------------------------------------------------------------------------


def test_thresholds_default_and_overrides(env):
    assert rules.load_thresholds() == rules.Thresholds()
    env.setenv("FINOPS_REQUIRED_LABELS", "owner, env")
    env.setenv("FINOPS_SPIKE_PCT", "50")
    t = rules.load_thresholds()
    assert t.required_labels == ("owner", "env") and t.spike_pct == 50.0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("FINOPS_SPIKE_PCT", "abc"),
        ("FINOPS_SPIKE_PCT", "nan"),
        ("FINOPS_IDLE_AVG_CPU", "2"),
        ("FINOPS_UTIL_DAYS", "30"),
        ("FINOPS_REQUIRED_LABELS", "Owner"),
        ("FINOPS_REQUIRED_LABELS", "a,b,c,d,e,f"),
    ],
)
def test_invalid_thresholds_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        rules.load_thresholds()


# ---- the tool ---------------------------------------------------------------------------------------------


def test_invalid_group_and_invalid_config_return_tool_errors(env):
    assert checks.run_finops_checks("everything")["error_code"] == "INVALID_PARAM"
    env.setenv("FINOPS_SPIKE_PCT", "abc")
    out = checks.run_finops_checks()
    assert out["ok"] is False and out["error_code"] == "INVALID_CONFIG"


def test_labels_group_flags_resources_missing_required_labels(env):
    out = checks.run_finops_checks("labels")
    assert out["ok"] is True and out["check_group"] == "labels"
    assert out["rules_run"] == ["LBL-001", "LBL-002"] and out["skipped"] == []
    # The fake inventory carries only env/team labels: three resource types lack all required labels.
    assert _rule_ids(out) == ["LBL-001"] * 3
    assert "savings" not in str(out["findings"]).lower()
    assert out["thresholds"]["required_labels"] == ["environment", "owner", "cost-center"]


def test_utilization_group_uses_thresholds_and_history_requirement(env):
    env.setenv("FINOPS_IDLE_AVG_CPU", "0.25")
    env.setenv("FINOPS_IDLE_PEAK_CPU", "0.5")
    # Default 14 days needs 7 days of data; the fake gives 3, so nothing can be judged.
    assert checks.run_finops_checks("utilization")["findings"] == []
    env.setenv("FINOPS_UTIL_DAYS", "3")
    out = checks.run_finops_checks("utilization")
    assert [(f["rule_id"], f["resource"]) for f in out["findings"]] == [("UTIL-001", "demo-vm-1")]
    assert "CPU is the only utilization signal" in " ".join(out["limitations"])


def test_spend_group_flags_increase_and_new_spend(env):
    assert checks.run_finops_checks("spend")["findings"] == []  # 25% and 40 USD are under the defaults
    env.setenv("FINOPS_SPIKE_PCT", "20")
    out = checks.run_finops_checks("spend")
    assert [f["resource"] for f in out["findings"]] == ["Compute Engine"]
    env.setenv("FINOPS_SPIKE_PCT", "30")
    env.setenv("FINOPS_MIN_AMOUNT", "10")
    out = checks.run_finops_checks("spend")
    assert [f["resource"] for f in out["findings"]] == ["Cloud Run"]


def test_a_failing_data_tool_skips_only_its_rules(env):
    env.setattr(
        checks,
        "get_inventory",
        lambda limit: {"ok": False, "error_code": "PERMISSION_DENIED", "message": "no access"},
    )
    out = checks.run_finops_checks("labels")
    assert out["ok"] is True
    assert out["skipped"] == [{"rule_ids": ["LBL-001"], "error_code": "PERMISSION_DENIED", "message": "no access"}]
    assert out["rules_run"] == ["LBL-002"]  # the spend-side label rule still ran


def test_no_required_labels_means_no_label_queries(env):
    env.setenv("FINOPS_REQUIRED_LABELS", "")
    out = checks.run_finops_checks("labels")
    assert out["findings"] == [] and out["rules_run"] == ["LBL-001"]


def test_utilization_rules_ask_for_the_least_used_resources(env):
    seen = []

    def fake_metrics(metric, days, limit, order):
        seen.append((metric, order))
        return {
            "ok": True,
            "truncated": True,
            "resources": [],
            "time_range": {"start": "a", "end": "b"},
            "data_source": "x",
        }

    env.setattr(checks, "get_resource_metrics", fake_metrics)
    out = checks.run_finops_checks("utilization")
    assert seen == [("vm_cpu", "lowest_first"), ("cloudsql_cpu", "lowest_first")]
    assert any("least used were checked" in x for x in out["limitations"])


def _cost_rows(rows, truncated=False):
    return {
        "data_source": "BigQuery billing export (test)",
        "time_range": {"start": "2026-11-01", "end": "2026-12-01"},
        "truncated": truncated,
        "rows": [
            {"group_key": k, "currency": c, "gross_cost": g, "credits": cr, "net_cost": g + cr}
            for k, c, g, cr in rows
        ],
    }


def test_concentration_flags_a_dominant_service_per_currency():
    summary = _cost_rows([("Compute", "USD", 700, 0), ("BigQuery", "USD", 200, 0), ("Run", "EUR", 90, 0)])
    out = rules.check_spend_concentration(summary, 60.0, 50.0)
    assert [(f.rule_id, f.resource) for f in out] == [("SPEND-002", "Compute")]  # EUR has one service: no comparison
    assert "77.8%" in out[0].evidence[0] and out[0].confidence == "high"
    assert rules.check_spend_concentration(summary, 80.0, 50.0) == []  # under the threshold
    assert rules.check_spend_concentration(summary, 60.0, 800.0) == []  # under the materiality floor


def test_concentration_truncation_lowers_confidence():
    summary = _cost_rows([("Compute", "USD", 700, 0), ("BigQuery", "USD", 200, 0)], truncated=True)
    assert rules.check_spend_concentration(summary, 60.0, 50.0)[0].confidence == "low"


def test_credit_dependence_uses_credits_over_gross_per_currency():
    summary = _cost_rows([("Compute", "USD", 800, -150), ("BigQuery", "USD", 200, -150), ("Run", "EUR", 500, -5)])
    out = rules.check_credit_dependence(summary, 20.0, 50.0)
    assert [f.rule_id for f in out] == ["SPEND-003"]
    assert "300.00 USD offset 30.0% of 1,000.00 USD" in out[0].evidence[0]
    assert rules.check_credit_dependence(summary, 40.0, 50.0) == []
    assert rules.check_credit_dependence(_cost_rows([("A", "USD", 100, 0)]), 0.0, 0.0) == []  # no credits, no finding


def test_spend_group_runs_the_new_spend_rules(env):
    out = checks.run_finops_checks("spend")
    assert out["rules_run"] == ["SPEND-001", "SPEND-002", "SPEND-003", "SPEND-004"]
    env.setenv("FINOPS_CONCENTRATION_PCT", "50")
    assert _rule_ids(checks.run_finops_checks("spend")) == ["SPEND-002"]  # Compute Engine is 50.5% of net spend
    env.setenv("FINOPS_CREDITS_PCT", "5")
    assert _rule_ids(checks.run_finops_checks("spend")) == ["SPEND-002", "SPEND-003"]  # 120 of 2300 gross is 5.2%


# ---- SPEND-004: daily cost anomalies ----------------------------------------------------------------------


def _daily(values_by_group, currency="USD", n=29, truncated=False):
    days = [f"2026-11-{d:02d}" if d <= 30 else f"2026-12-{d - 30:02d}" for d in range(1, n + 1)]
    return {
        "data_source": "BigQuery billing export (test)",
        "days": days,
        "truncated": truncated,
        "series": [{"group_key": k, "currency": currency, "values": v} for k, v in values_by_group.items()],
    }


def test_anomaly_flags_a_day_far_above_the_typical_day():
    s = _daily({"Compute Engine": [20.0] * 28 + [90.0]})
    [f] = rules.check_cost_anomalies(s, 4.0, 50.0)
    assert f.rule_id == "SPEND-004" and f.resource == "Compute Engine" and f.confidence == "medium"
    assert "90.00 USD" in f.evidence[0] and "typical day of 20.00 USD" in f.evidence[0] and "+70.00" in f.evidence[0]
    assert "4.5x" in f.title
    assert "2026-11-01 to 2026-11-28" in f.evidence[1]


def test_anomaly_ignores_normal_noise_drops_and_small_amounts():
    noisy = [18.0, 22.0] * 14  # typical 20, robust spread about 3
    assert rules.check_cost_anomalies(_daily({"A": noisy + [26.0]}), 4.0, 0.0) == []  # under four spreads
    assert rules.check_cost_anomalies(_daily({"A": [20.0] * 28 + [5.0]}), 4.0, 0.0) == []  # a drop is not flagged
    assert rules.check_cost_anomalies(_daily({"A": [20.0] * 28 + [90.0]}), 4.0, 100.0) == []  # under materiality
    assert rules.check_cost_anomalies(_daily({"A": [20.0] * 28 + [90.0]}), 100.0, 50.0) == []  # under the score


def test_anomaly_robust_to_earlier_spikes_and_skips_young_or_sporadic_groups():
    earlier_spikes = [20.0] * 24 + [300.0, 300.0, 300.0, 300.0]  # 4 bad days barely move median and MAD
    assert len(rules.check_cost_anomalies(_daily({"A": earlier_spikes + [150.0]}), 4.0, 50.0)) == 1
    new_group = [0.0] * 20 + [20.0] * 8 + [90.0]  # only 8 active baseline days: SPEND-001 covers new spend
    sporadic = ([0.0, 20.0] * 7) + [0.0] * 14 + [90.0]  # 7 active days
    assert rules.check_cost_anomalies(_daily({"New": new_group, "Rare": sporadic}), 4.0, 50.0) == []


def test_anomaly_needs_a_full_window_and_orders_by_excess():
    assert rules.check_cost_anomalies(_daily({"A": [20.0] * 19 + [90.0]}, n=20), 4.0, 50.0) == []
    s = _daily({"Small": [20.0] * 28 + [90.0], "Big": [40.0] * 28 + [400.0]})
    assert [f.resource for f in rules.check_cost_anomalies(s, 4.0, 50.0)] == ["Big", "Small"]


def test_spend_check_reports_an_anomaly_from_the_billing_series(env):
    env.setattr("fakes.DAILY_LATEST", 120.0)
    out = checks.run_finops_checks("spend")
    anomalies = [f for f in out["findings"] if f["rule_id"] == "SPEND-004"]
    assert [f["resource"] for f in anomalies] == ["Compute Engine"] and "SPEND-004" in out["rules_run"]
    assert any("latest complete day" in x for x in out["limitations"])
    env.setenv("FINOPS_ANOMALY_SCORE", "100000")  # out of range: the whole check refuses instead of weakening
    assert checks.run_finops_checks("spend")["error_code"] == "INVALID_CONFIG"


def test_daily_series_tool_zero_fills_and_validates_input(env):
    from finops_agent.tools import billing

    out = billing.get_daily_cost_series("service")
    assert out["ok"] and len(out["days"]) == 29
    assert [s["group_key"] for s in out["series"]] == ["Compute Engine", "BigQuery"]
    assert out["series"][0]["values"][-1] == 20.0 and not out["truncated"]
    for bad in (("project; DROP", 29), ("service", 3), ("service", 61), ("service", True)):
        assert billing.get_daily_cost_series(*bad)["error_code"] == "INVALID_PARAM"


def test_overrides_beat_environment_and_defaults_and_are_validated(env):
    env.setenv("FINOPS_SPIKE_PCT", "50")
    assert rules.load_thresholds().spike_pct == 50.0
    with rules.use_threshold_overrides({"spike_pct": 10, "required_labels": ["team"], "util_days": 7}):
        t = rules.load_thresholds()
        assert (t.spike_pct, t.required_labels, t.util_days) == (10.0, ("team",), 7)
        assert t.min_amount == 50.0  # untouched keys fall back
    assert rules.load_thresholds().spike_pct == 50.0  # the override ends with the block
    with rules.use_threshold_overrides({"spike_pct": 99999}), pytest.raises(ValueError, match="between"):
        rules.load_thresholds()


@pytest.mark.parametrize(
    "bad", ["x", {"unknown": 1}, {"spike_pct": True}, {"spike_pct": float("nan")}, {"util_days": 1.5}]
)
def test_parse_overrides_rejects_bad_input(bad):
    with pytest.raises(ValueError, match="overrides|unknown|number|whole"):
        rules.parse_overrides(bad)


def test_a_bad_override_makes_the_tool_return_an_error_value(env):
    with rules.use_threshold_overrides({"spike_pct": -5}):
        out = checks.run_finops_checks("spend")
    assert out["ok"] is False and out["error_code"] == "INVALID_CONFIG"
