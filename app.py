"""Streamlit approval console for the churn-risk HITL workflow."""

from __future__ import annotations

from uuid import uuid4

import streamlit as st

from graph import graph
from models import load_audit_log


st.set_page_config(
    page_title="HITL Churn Risk | Dương Minh Quân",
    page_icon="🧭",
    layout="wide",
)


def workflow_config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def resume_with_decision(
    decision: str, reviewer_id: str, edited_action: str | None = None
) -> None:
    """Update the paused checkpoint and continue from the interrupted node."""

    thread_id = st.session_state.thread_id
    updates = {"human_decision": decision, "reviewer_id": reviewer_id}
    if edited_action is not None:
        updates["proposed_action"] = edited_action

    config = workflow_config(thread_id)
    graph.update_state(config, updates)
    graph.invoke(None, config)
    st.session_state.last_thread_id = thread_id
    st.session_state.thread_id = None
    st.rerun()


st.title("Agent Human-in-the-Loop: Churn Risk")
st.caption("Dương Minh Quân · MSSV 2A202601903 · Lab 27")

if "thread_id" not in st.session_state:
    st.session_state.thread_id = None
if "last_thread_id" not in st.session_state:
    st.session_state.last_thread_id = None

with st.sidebar:
    st.header("Cấu hình đánh giá")
    reviewer_id = st.text_input("Reviewer ID", value="reviewer_quan")
    st.info(
        "Hard rule được xét trước confidence: `increase_credit_limit` luôn phải "
        "qua Human Review."
    )

input_col, guide_col = st.columns([3, 2])
with input_col:
    with st.form("customer_form"):
        customer_id = st.text_input("Customer ID", value="CUS-2A202601903-001")
        churn_probability = st.slider(
            "Churn probability", 0.0, 1.0, 0.72, 0.01
        )
        lifetime_value = st.number_input(
            "Lifetime value (VND)", min_value=0, value=80_000_000, step=5_000_000
        )
        days_inactive = st.number_input(
            "Số ngày không hoạt động", min_value=0, value=30, step=1
        )
        submitted = st.form_submit_button(
            "Đánh giá khách hàng", type="primary", use_container_width=True
        )

    if submitted:
        if not customer_id.strip():
            st.error("Customer ID không được để trống.")
        else:
            new_thread_id = f"{customer_id.strip()}-{uuid4().hex}"
            st.session_state.thread_id = new_thread_id
            initial_state = {
                "customer_id": customer_id.strip(),
                "proposed_action": "",
                "confidence_score": 0.0,
                "reasoning": "",
                "human_decision": None,
                "customer_data": {
                    "churn_probability": churn_probability,
                    "lifetime_value": lifetime_value,
                    "days_inactive": days_inactive,
                },
            }
            graph.invoke(initial_state, workflow_config(new_thread_id))
            snapshot = graph.get_state(workflow_config(new_thread_id))
            if not snapshot.next:
                st.session_state.last_thread_id = new_thread_id
                st.session_state.thread_id = None
            st.rerun()

with guide_col:
    st.subheader("Kịch bản nhanh")
    st.markdown(
        """
        - **Auto Execute:** churn dưới 65% → `send_email`, confidence 90%.
        - **Escalate:** churn từ 65% → `send_email`, confidence 82%.
        - **Policy Override:** churn từ 80% và LTV từ 100 triệu →
          `increase_credit_limit`, luôn review dù confidence cao.
        """
    )

active_thread = st.session_state.thread_id
if active_thread:
    config = workflow_config(active_thread)
    snapshot = graph.get_state(config)
    values = snapshot.values

    if "execute_high_risk_action" in snapshot.next:
        st.divider()
        st.warning("Workflow đang tạm dừng trước hành động rủi ro cao.")
        metric_col, action_col = st.columns(2)
        metric_col.metric("Confidence", f"{values['confidence_score']:.0%}")
        action_col.metric("Proposed action", values["proposed_action"])
        st.markdown(f"**Customer ID:** `{values['customer_id']}`")
        st.markdown(f"**Agent reasoning:** {values['reasoning']}")

        approve_col, reject_col, edit_col = st.columns(3)
        with approve_col:
            if st.button("Approve", type="primary", use_container_width=True):
                resume_with_decision("approve", reviewer_id.strip() or "anonymous")
        with reject_col:
            if st.button("Reject", use_container_width=True):
                resume_with_decision("reject", reviewer_id.strip() or "anonymous")
        with edit_col:
            with st.popover("Edit", use_container_width=True):
                with st.form("edit_action_form"):
                    edited_action = st.text_input(
                        "Hành động sau chỉnh sửa", value=values["proposed_action"]
                    )
                    confirm_edit = st.form_submit_button("Lưu và thực thi")
                if confirm_edit:
                    if edited_action.strip():
                        resume_with_decision(
                            "edit",
                            reviewer_id.strip() or "anonymous",
                            edited_action.strip(),
                        )
                    else:
                        st.error("Hành động chỉnh sửa không được để trống.")

last_thread = st.session_state.last_thread_id
if last_thread:
    last_snapshot = graph.get_state(workflow_config(last_thread))
    if last_snapshot.values.get("execution_result"):
        st.success(last_snapshot.values["execution_result"])

st.divider()
st.subheader("Audit trail")
try:
    audit_history = load_audit_log()
    if audit_history:
        st.dataframe(audit_history[::-1], use_container_width=True, hide_index=True)
    else:
        st.info("Chưa có quyết định nào được ghi nhận.")
except (OSError, ValueError) as error:
    st.error(f"Không thể đọc audit log: {error}")

