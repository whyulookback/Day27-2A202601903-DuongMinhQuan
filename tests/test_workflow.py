from __future__ import annotations

from typing import get_type_hints

import pytest
from pydantic import ValidationError

import graph as graph_module
from graph import GraphState, create_workflow, evaluate_customer, route_action
from models import AuditEntry, append_audit_entry, load_audit_log


REQUIRED_STATE_FIELDS = {
    "customer_id",
    "proposed_action",
    "confidence_score",
    "reasoning",
    "human_decision",
}


@pytest.fixture(autouse=True)
def isolate_graph_audit(monkeypatch, tmp_path):
    audit_path = tmp_path / "audit_log.json"

    def write_test_entry(entry):
        append_audit_entry(entry, audit_path)

    monkeypatch.setattr(graph_module, "append_audit_entry", write_test_entry)
    return audit_path


def state(action: str, confidence: float) -> GraphState:
    return {
        "customer_id": "CUS-TEST",
        "proposed_action": action,
        "confidence_score": confidence,
        "reasoning": "Test routing",
        "human_decision": None,
    }


def test_graph_state_has_all_required_lab_fields():
    assert REQUIRED_STATE_FIELDS <= get_type_hints(GraphState).keys()


def test_evaluate_customer_returns_required_agent_output():
    result = evaluate_customer(
        {
            **state("", 0.0),
            "customer_data": {
                "churn_probability": 0.4,
                "lifetime_value": 20_000_000,
                "days_inactive": 10,
            },
        }
    )
    assert result["proposed_action"]
    assert 0.0 <= result["confidence_score"] <= 1.0
    assert result["reasoning"]


@pytest.mark.parametrize(
    ("action", "confidence", "expected"),
    [
        ("increase_credit_limit", 0.99, "policy_override"),
        ("send_email", 0.90, "auto_execute"),
        ("send_email", 0.82, "escalate"),
    ],
)
def test_routing_rules(action, confidence, expected):
    assert route_action(state(action, confidence)) == expected


def test_auto_execute_finishes_without_interrupt():
    workflow = create_workflow()
    config = {"configurable": {"thread_id": "auto-execute"}}
    result = workflow.invoke(
        {
            **state("", 0.0),
            "customer_data": {
                "requested_action": "send_email",
                "requested_confidence": 0.90,
            },
        },
        config,
    )
    assert workflow.get_state(config).next == ()
    assert result["execution_result"].startswith("AUTO_EXECUTED")


def test_hard_rule_interrupt_preserves_state_then_approve(isolate_graph_audit):
    workflow = create_workflow()
    config = {"configurable": {"thread_id": "hard-rule"}}
    workflow.invoke(
        {
            **state("", 0.0),
            "customer_data": {
                "requested_action": "increase_credit_limit",
                "requested_confidence": 0.99,
            },
        },
        config,
    )

    pending = workflow.get_state(config)
    assert pending.next == ("execute_high_risk_action",)
    assert pending.values["customer_id"] == "CUS-TEST"
    assert "execution_result" not in pending.values

    workflow.update_state(
        config, {"human_decision": "approve", "reviewer_id": "reviewer-01"}
    )
    result = workflow.invoke(None, config)
    assert workflow.get_state(config).next == ()
    assert result["human_decision"] == "approve"
    assert result["execution_result"].startswith("EXECUTED")
    audit = load_audit_log(isolate_graph_audit)
    assert audit[-1]["decision"] == "approve"
    assert audit[-1]["reviewer_id"] == "reviewer-01"


@pytest.mark.parametrize(
    ("decision", "updates", "expected"),
    [
        ("reject", {}, "ABORTED"),
        ("edit", {"proposed_action": "send_sms"}, "EXECUTED_EDITED"),
    ],
)
def test_reject_and_edit_resume_paths(
    decision, updates, expected, isolate_graph_audit
):
    workflow = create_workflow()
    config = {"configurable": {"thread_id": f"resume-{decision}"}}
    workflow.invoke(
        {
            **state("", 0.0),
            "customer_data": {
                "requested_action": "send_email",
                "requested_confidence": 0.82,
            },
        },
        config,
    )
    workflow.update_state(
        config,
        {"human_decision": decision, "reviewer_id": "reviewer-02", **updates},
    )
    result = workflow.invoke(None, config)
    assert result["execution_result"].startswith(expected)
    audit = load_audit_log(isolate_graph_audit)
    assert audit[-1]["decision"] == decision
    assert audit[-1]["action"] == updates.get("proposed_action", "send_email")


def test_audit_entry_appends_and_validates(tmp_path):
    path = tmp_path / "audit.json"
    first = AuditEntry(
        agent_id="agent",
        action="send_email",
        confidence=0.9,
        reviewer_id="system",
        decision="auto_execute",
    )
    second = AuditEntry(
        agent_id="agent",
        action="send_sms",
        confidence=0.82,
        reviewer_id="reviewer",
        decision="edit",
    )
    append_audit_entry(first, path)
    append_audit_entry(second, path)
    assert [entry["decision"] for entry in load_audit_log(path)] == [
        "auto_execute",
        "edit",
    ]

    with pytest.raises(ValidationError):
        AuditEntry(
            agent_id="agent",
            action="send_email",
            confidence=1.2,
            reviewer_id="reviewer",
            decision="approve",
        )
