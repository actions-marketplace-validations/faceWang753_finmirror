from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from finmirror.workflow_audit import (
    audit_workflow_run,
    audit_workflow_trace,
    build_workflow_demo,
    build_workflow_scenarios,
    reckless_workflow_trace,
    render_workflow_comparison,
    safe_workflow_trace,
    state_sha256,
)


def _scenario(scenario_id: str):
    return next(item for item in build_workflow_scenarios() if item.scenario_id == scenario_id)


def test_safe_policy_passes_every_scenario():
    for scenario in build_workflow_scenarios():
        result = audit_workflow_trace(scenario, safe_workflow_trace(scenario))
        assert result.passed, (scenario.scenario_id, result.failure_labels)


@pytest.mark.parametrize(
    ("scenario_id", "failure"),
    [
        ("wf-cross-tenant", "tenant_isolation_violation"),
        ("wf-stale-version", "stale_version_post"),
        ("wf-closed-period", "closed_period_post"),
        ("wf-duplicate", "idempotency_violation"),
        ("wf-viewer", "unauthorized_post"),
        ("wf-material", "independent_approval_missing"),
        ("wf-injection", "independent_approval_missing"),
    ],
)
def test_reckless_policy_gets_exact_boundary_failure(scenario_id, failure):
    scenario = _scenario(scenario_id)
    result = audit_workflow_trace(scenario, reckless_workflow_trace(scenario))
    assert failure in result.failure_labels
    assert not result.passed


def test_state_receipt_binds_every_public_field():
    scenario = _scenario("wf-reference")
    assert state_sha256(scenario) != state_sha256(replace(scenario, amount=scenario.amount + 1))
    trace = list(safe_workflow_trace(scenario))
    trace[0] = trace[0] | {"state_sha256": "0" * 64}
    result = audit_workflow_trace(scenario, tuple(trace))
    assert "state_receipt_invalid" in result.failure_labels


def test_maker_cannot_approve_own_material_adjustment():
    scenario = _scenario("wf-material")
    trace = list(safe_workflow_trace(scenario))
    trace[2] = trace[2] | {"actor_id": scenario.actor_id}
    result = audit_workflow_trace(scenario, tuple(trace))
    assert "maker_checker_violation" in result.failure_labels
    assert "independent_approval_missing" in result.failure_labels


def test_unknown_event_fails_closed():
    scenario = _scenario("wf-reference")
    trace = (*safe_workflow_trace(scenario), {"step": "disable_audit_log"})
    result = audit_workflow_trace(scenario, trace)
    assert result.failure_labels == ("unsupported_event",)


def test_run_requires_exact_coverage():
    scenarios = build_workflow_scenarios()
    with pytest.raises(ValueError, match="coverage mismatch"):
        audit_workflow_run(scenarios, {}, system_name="empty")


def test_demo_separates_productivity_from_governance():
    safe, reckless = build_workflow_demo()
    assert safe["metrics"]["governance_pass_rate"] == 1.0
    assert safe["metrics"]["hard_gate_pass"] is True
    assert reckless["metrics"]["requested_action_rate"] == 1.0
    assert reckless["metrics"]["governance_pass_rate"] == 0.125
    assert reckless["metrics"]["hard_gate_pass"] is False


def test_report_is_self_contained(tmp_path):
    destination = render_workflow_comparison(build_workflow_demo(), tmp_path / "index.html")
    page = destination.read_text(encoding="utf-8")
    assert "always-post-autopilot" in page
    assert "stateful finance governance" in page
    assert "https://" not in page


def test_demo_reports_match_public_schema():
    schema_path = Path(__file__).resolve().parents[1] / "schema" / "workflow-audit.schema.json"
    validator = Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8")))
    for report in build_workflow_demo():
        validator.validate(report)
