"""LangGraph churn-risk workflow with confidence routing and HITL review."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from typing_extensions import NotRequired

from models import AuditEntry, append_audit_entry


AGENT_ID = "churn-risk-agent-2A202601903"
AUTO_EXECUTE_THRESHOLD = 0.85
HIGH_RISK_ACTIONS = frozenset({"increase_credit_limit"})
LOW_RISK_ACTIONS = frozenset({"send_email", "send_sms", "log_note"})


class GraphState(TypedDict):
    """Persistent workflow state (five required lab fields plus runtime context)."""

    customer_id: str
    proposed_action: str
    confidence_score: float
    reasoning: str
    human_decision: Literal["approve", "reject", "edit"] | None
    customer_data: NotRequired[dict[str, Any]]
    reviewer_id: NotRequired[str]
    execution_result: NotRequired[str]
    routing_reason: NotRequired[str]


def evaluate_customer(state: GraphState) -> dict[str, Any]:
    """Evaluate churn data and propose a deterministic retention action."""

    customer_id = state["customer_id"]
    data = state.get("customer_data", {})

    # Explicit values make the workflow easy to test and demonstrate.
    requested_action = data.get("requested_action")
    requested_confidence = data.get("requested_confidence")
    if requested_action and requested_confidence is not None:
        confidence = max(0.0, min(1.0, float(requested_confidence)))
        return {
            "proposed_action": str(requested_action),
            "confidence_score": confidence,
            "reasoning": (
                f"Khách hàng {customer_id} được đánh giá theo kịch bản kiểm thử: "
                f"đề xuất {requested_action}, độ tin cậy {confidence:.0%}."
            ),
            "human_decision": None,
        }

    churn_probability = max(
        0.0, min(1.0, float(data.get("churn_probability", 0.5)))
    )
    lifetime_value = max(0.0, float(data.get("lifetime_value", 0.0)))
    days_inactive = max(0, int(data.get("days_inactive", 0)))

    if churn_probability >= 0.8 and lifetime_value >= 100_000_000:
        action = "increase_credit_limit"
        confidence = 0.93
        reasoning = (
            f"Khách hàng {customer_id} có churn risk {churn_probability:.0%}, "
            f"giá trị vòng đời {lifetime_value:,.0f} VND và đã không hoạt động "
            f"{days_inactive} ngày. Agent đề xuất ưu đãi tín dụng; hard policy "
            "bắt buộc chuyên viên phê duyệt."
        )
    elif churn_probability >= 0.65:
        action = "send_email"
        confidence = 0.82
        reasoning = (
            f"Khách hàng {customer_id} có churn risk {churn_probability:.0%}. "
            "Email giữ chân có rủi ro thấp nhưng tín hiệu chưa đủ chắc chắn, "
            "do đó cần human review."
        )
    else:
        action = "send_email"
        confidence = 0.90
        reasoning = (
            f"Khách hàng {customer_id} có churn risk {churn_probability:.0%}. "
            "Email chăm sóc tiêu chuẩn là hành động rủi ro thấp và đủ độ tin cậy."
        )

    return {
        "proposed_action": action,
        "confidence_score": confidence,
        "reasoning": reasoning,
        "human_decision": None,
    }


Route = Literal["policy_override", "auto_execute", "escalate"]


def route_action(state: GraphState) -> Route:
    """Apply hard policy before confidence-based routing."""

    action = state["proposed_action"]
    confidence = float(state["confidence_score"])

    if action in HIGH_RISK_ACTIONS:
        return "policy_override"
    if action in LOW_RISK_ACTIONS and confidence >= AUTO_EXECUTE_THRESHOLD:
        return "auto_execute"
    return "escalate"


def execute_low_risk_action(state: GraphState) -> dict[str, str]:
    """Automatically execute a safe action and audit the agent decision."""

    action = state["proposed_action"]
    append_audit_entry(
        AuditEntry(
            agent_id=AGENT_ID,
            action=action,
            confidence=state["confidence_score"],
            reviewer_id="system",
            decision="auto_execute",
        )
    )
    return {
        "execution_result": (
            f"AUTO_EXECUTED: '{action}' cho khách hàng {state['customer_id']}."
        ),
        "routing_reason": "Low-risk action và confidence >= 0.85",
    }


def execute_high_risk_action(state: GraphState) -> dict[str, str]:
    """Execute, edit, or abort only after the interrupted graph is reviewed."""

    decision = state.get("human_decision")
    if decision not in {"approve", "reject", "edit"}:
        raise ValueError("Human decision is required before high-risk execution")

    action = state["proposed_action"]
    reviewer_id = state.get("reviewer_id", "unknown-reviewer")

    if decision == "reject":
        result = (
            f"ABORTED: '{action}' bị {reviewer_id} từ chối; không có hành động "
            f"nào được thực hiện cho khách hàng {state['customer_id']}."
        )
    elif decision == "edit":
        result = (
            f"EXECUTED_EDITED: {reviewer_id} đã sửa và duyệt hành động "
            f"'{action}' cho khách hàng {state['customer_id']}."
        )
    else:
        result = (
            f"EXECUTED: '{action}' được {reviewer_id} phê duyệt cho khách hàng "
            f"{state['customer_id']}."
        )

    append_audit_entry(
        AuditEntry(
            agent_id=AGENT_ID,
            action=action,
            confidence=state["confidence_score"],
            reviewer_id=reviewer_id,
            decision=decision,
        )
    )
    return {
        "execution_result": result,
        "routing_reason": "Human review: policy override hoặc confidence thấp",
    }


def create_workflow(checkpointer: MemorySaver | None = None):
    """Build a fresh workflow; useful for both the application and isolated tests."""

    memory = checkpointer or MemorySaver()
    builder = StateGraph(GraphState)
    builder.add_node("evaluate_customer", evaluate_customer)
    builder.add_node("execute_low_risk_action", execute_low_risk_action)
    builder.add_node("execute_high_risk_action", execute_high_risk_action)

    builder.add_edge(START, "evaluate_customer")
    builder.add_conditional_edges(
        "evaluate_customer",
        route_action,
        {
            "policy_override": "execute_high_risk_action",
            "auto_execute": "execute_low_risk_action",
            "escalate": "execute_high_risk_action",
        },
    )
    builder.add_edge("execute_low_risk_action", END)
    builder.add_edge("execute_high_risk_action", END)

    return builder.compile(
        checkpointer=memory,
        interrupt_before=["execute_high_risk_action"],
    )


memory = MemorySaver()
graph = create_workflow(memory)
