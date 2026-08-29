# Lab 27: Agent Human-in-the-Loop cho đánh giá Churn Risk

| Thông tin | Chi tiết |
|---|---|
| Sinh viên | **Dương Minh Quân** |
| MSSV | **2A202601903** |
| Chủ đề | LangGraph, Human-in-the-Loop, Streamlit, Audit Trail |
| Phiên bản Python | 3.10 trở lên |

## 1. Tổng quan

Dự án xây dựng một workflow đánh giá nguy cơ khách hàng rời bỏ (churn risk).
Agent phân tích dữ liệu khách hàng, đề xuất hành động giữ chân và cung cấp độ
tin cậy cùng lập luận. Workflow sau đó áp dụng hard policy và confidence routing
để quyết định:

- tự động thực thi hành động rủi ro thấp;
- tạm dừng graph để chuyên viên phê duyệt;
- cho phép chuyên viên **Approve**, **Reject** hoặc **Edit** đề xuất;
- tiếp tục graph từ checkpoint và ghi lại toàn bộ quyết định vào audit trail.

Logic đánh giá trong lab là deterministic và chạy offline. Cách tiếp cận này
giúp kết quả lặp lại, dễ kiểm thử và tập trung đúng vào cơ chế HITL.

## 2. Mục tiêu đạt được

- Xây dựng `GraphState` lưu xuyên suốt workflow và checkpoint.
- Tạo node `evaluate_customer(state)` trả về `proposed_action`,
  `confidence_score` và `reasoning`.
- Áp dụng hard policy trước confidence threshold.
- Tự động thực thi action rủi ro thấp khi confidence đủ cao.
- Dừng graph trước node thực thi action rủi ro cao bằng `interrupt_before`.
- Cập nhật state và resume graph sau quyết định của reviewer.
- Ghi audit cho cả quyết định tự động và quyết định của con người.
- Kiểm thử các nhánh Auto Execute, Policy Override, Escalation, Approve,
  Reject và Edit.

## 3. Kiến trúc workflow

```text
Customer Data
     │
     ▼
evaluate_customer
     │
     │ proposed_action
     │ confidence_score
     │ reasoning
     ▼
route_action
     │
     ├── Auto Execute ───────────────► execute_low_risk_action ──► END
     │                                      │
     │                                      ▼
     │                                audit_log.json
     │
     └── Policy Override / Escalate ─► [INTERRUPT BEFORE]
                                            │
                                            ▼
                                      Streamlit Review
                                      /      |      \
                                 Approve  Reject   Edit
                                      \      |      /
                                            ▼
                                      update_state
                                            │
                                            ▼
                                      invoke(None)
                                            │
                                            ▼
                                execute_high_risk_action
                                            │
                                            ▼
                                      audit_log.json
```

Graph được compile với checkpoint trong bộ nhớ và dừng ngay trước node thực
thi rủi ro cao:

```python
memory = MemorySaver()
graph = builder.compile(
    checkpointer=memory,
    interrupt_before=["execute_high_risk_action"],
)
```

## 4. Cấu trúc project

```text
.
├── app.py
├── graph.py
├── models.py
├── audit_log.json
├── requirements.txt
└── tests/
    └── test_workflow.py
```

| File | Trách nhiệm |
|---|---|
| `graph.py` | Khai báo state, agent node, routing, execution nodes và compile graph |
| `models.py` | Khai báo Pydantic `AuditEntry`, đọc và append audit history |
| `app.py` | Streamlit dashboard, approval controls và resume logic |
| `audit_log.json` | Lưu lịch sử quyết định dưới dạng JSON array |
| `tests/test_workflow.py` | Kiểm thử state, routing, interrupt/resume và audit |

## 5. Thiết kế State và Audit

### GraphState

State chứa đầy đủ năm trường bắt buộc:

```python
class GraphState(TypedDict):
    customer_id: str
    proposed_action: str
    confidence_score: float
    reasoning: str
    human_decision: Literal["approve", "reject", "edit"] | None
```

Các trường context như `customer_data`, `reviewer_id`, `execution_result` và
`routing_reason` được bổ sung để hỗ trợ UI và theo dõi kết quả thực thi.

### AuditEntry

Mỗi bản ghi audit có các trường:

```python
class AuditEntry(BaseModel):
    timestamp: datetime
    agent_id: str
    action: str
    confidence: float
    reviewer_id: str
    decision: Literal["auto_execute", "approve", "reject", "edit"]
```

Pydantic kiểm tra confidence thuộc đoạn `[0.0, 1.0]` và giới hạn decision vào
các giá trị hợp lệ. Khi ghi audit, ứng dụng đọc lịch sử hiện tại, append entry
mới và thay file tạm bằng thao tác atomic. Vì vậy entry mới không ghi đè mất
lịch sử trước đó.

> Trong production, JSON nên được thay bằng append-only database hoặc event
> store có transaction, access control và retention policy.

## 6. Chính sách Routing

Routing luôn kiểm tra hard policy trước confidence:

| Ưu tiên | Điều kiện | Kết quả |
|---:|---|---|
| 1 | Action thuộc hard policy, ví dụ `increase_credit_limit` | Policy Override → Human Review |
| 2 | Action rủi ro thấp và confidence ≥ `0.85` | Auto Execute |
| 3 | Các trường hợp còn lại | Escalate → Human Review |

Ba trường hợp bắt buộc của đề bài:

| Proposed action | Confidence | Kết quả mong đợi |
|---|---:|---|
| `increase_credit_limit` | `0.99` | Human Review |
| `send_email` | `0.90` | `execute_low_risk_action` |
| `send_email` | `0.82` | Human Review |

Việc xét hard policy trước confidence ngăn một action có ảnh hưởng tài chính
được tự động thực thi chỉ vì agent tự báo confidence cao.

## 7. Human Review và Resume

Khi graph đang pending, Streamlit hiển thị customer ID, proposed action,
confidence và reasoning. Reviewer có ba lựa chọn:

- **Approve:** giữ nguyên action, cập nhật `human_decision="approve"`.
- **Reject:** cập nhật `human_decision="reject"`; execution node abort action.
- **Edit:** cập nhật `human_decision="edit"` và thay `proposed_action` bằng
  action đã chỉnh sửa.

State được cập nhật và workflow được resume bằng đúng `thread_id`:

```python
graph.update_state(config, updates)
result = graph.invoke(None, config)
```

Nếu dùng một `thread_id` khác khi gọi `get_state`, `update_state` hoặc resume,
workflow sẽ không tìm thấy checkpoint đang pending.

## 8. Cài đặt và sử dụng

### Tạo môi trường

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### Chạy Streamlit

```powershell
streamlit run app.py
```

Mở địa chỉ Streamlit hiển thị trong terminal, nhập thông tin khách hàng và bấm
**Đánh giá khách hàng**.

### Chạy kiểm thử

```powershell
python -m pytest -q
```

Kết quả tại thời điểm hoàn thành:

```text
..........                                                               [100%]
10 passed
```

## 9. Ma trận tự kiểm tra

| Hạng mục | Tiêu chí | Trạng thái |
|---|---|:---:|
| State | Có đủ năm field bắt buộc | ✅ |
| State | Không mất dữ liệu khi interrupt | ✅ |
| Agent | Trả về action, confidence và reasoning | ✅ |
| Confidence | Luôn nằm trong `[0.0, 1.0]` | ✅ |
| Hard Rule | `increase_credit_limit` luôn cần review | ✅ |
| Auto Execute | `send_email`, confidence `0.90` tự động chạy | ✅ |
| Escalation | `send_email`, confidence `0.82` dừng để review | ✅ |
| Interrupt | High-risk node chưa chạy trước review | ✅ |
| Approve | Update state và resume thành công | ✅ |
| Reject | Action bị abort | ✅ |
| Edit | Action mới được lưu và thực thi | ✅ |
| Audit | Auto/Approve/Reject/Edit đều được append | ✅ |
| UI | Hiển thị action, confidence, reasoning và ba nút review | ✅ |

## 10. Reflection Questions

### Câu 1 — Nên dùng `interrupt_before` hay `interrupt_after` khi rewrite email?

Nên dùng:

```python
interrupt_after=["generate_retention_email"]
```

Mục tiêu là để con người chỉnh sửa **email vừa được generate** trước khi email
đi tới routing node. Vì vậy node generate phải chạy xong để draft được ghi vào
state, sau đó graph mới dừng:

```text
generate_retention_email
          │
          ▼
    INTERRUPT AFTER
          │
          ▼
 Human đọc/rewrite draft
          │
          ▼
      routing_node
```

Nếu dùng `interrupt_before=["generate_retention_email"]`, graph dừng khi draft
chưa tồn tại nên reviewer chưa có nội dung để rewrite. Về kỹ thuật, dừng bằng
`interrupt_before=["routing_node"]` cũng tạo ra ranh giới tương tự, nhưng
`interrupt_after` tại node generate thể hiện đúng chủ đích hơn: output vừa sinh
ra phải được review trước mọi bước downstream.

### Câu 2 — Làm thế nào giảm Alert Fatigue khi có 500 email confidence 0.82?

Không nên chỉ hạ threshold từ `0.85` xuống `0.82`, vì thay đổi này chuyển toàn
bộ rủi ro thành auto-execute mà chưa chứng minh chất lượng agent. Giải pháp cụ
thể là triển khai **review queue theo nhóm kết hợp sampling và batch approval**:

1. Group các email có cùng campaign, template, risk segment và reasoning.
2. UI hiển thị một representative sample cùng diff của các biến cá nhân hóa,
   thay vì 500 alert riêng lẻ.
3. Reviewer có thể **Approve batch**, **Reject batch** hoặc sửa template một lần
   rồi áp dụng cho cả nhóm.
4. Chỉ bắt buộc review một tỷ lệ mẫu, ví dụ 10%, đối với action `send_email`
   rủi ro thấp; 90% còn lại được phát hành theo policy nếu mẫu đạt chuẩn.
5. Nếu mẫu có lỗi hoặc complaint rate tăng, hệ thống tự động tăng sampling rate
   hoặc chuyển toàn bộ batch về manual review.

UI nên ưu tiên hàng đợi theo expected loss thay vì chỉ theo confidence. Các
action tài chính, khách hàng nhạy cảm, dữ liệu thiếu hoặc email khác biệt lớn
được đưa lên trước; email chuẩn có rủi ro thấp được gom nhóm phía sau.

Ở tầng architecture, cần thêm feedback loop để lưu kết quả review và dùng dữ
liệu đó recalibrate model. Nếu historical data chứng minh email ở vùng
confidence 0.82 đạt chất lượng yêu cầu, policy có thể điều chỉnh threshold theo
từng action thay vì dùng một ngưỡng `0.85` chung cho mọi loại hành động.

Thiết kế này giảm số lần click, vẫn duy trì kiểm soát chất lượng và tránh việc
reviewer hình thành thói quen bấm Approve theo phản xạ.

### Câu 3 — Vì sao không nên tin hoàn toàn confidence do LLM tự báo?

Confidence do LLM sinh ra thường là một con số trong output ngôn ngữ, không
phải xác suất đã được hiệu chỉnh thống kê. LLM có thể đưa ra câu trả lời rất
thuyết phục và confidence `0.95` ngay cả khi:

- dữ liệu thu nhập bị thiếu, cũ hoặc sai;
- model suy diễn một giá trị không tồn tại trong nguồn dữ liệu;
- prompt khiến model có xu hướng báo confidence cao;
- lỗi phân phối dữ liệu khiến model gặp tình huống khác dữ liệu huấn luyện;
- reasoning và confidence cùng xuất phát từ một model nên lỗi có tính tương
  quan, không phải hai nguồn xác nhận độc lập.

Với `increase_credit_limit`, hậu quả là quyết định tài chính có thể dựa trên
thu nhập không chính xác. Vì vậy hard policy vẫn phải yêu cầu Human Review bất
kể confidence là `0.95` hay `0.99`.

Trước routing, confidence nên được calibrate theo quy trình sau:

1. Tạo tập validation có nhãn thực tế, gồm kết quả thu nhập đã xác minh và chất
   lượng của từng proposed action.
2. Chạy agent trên tập này và lưu raw score, loại action, data quality, phân
   khúc khách hàng và kết quả đúng/sai.
3. Đo calibration bằng reliability diagram, Brier score hoặc Expected
   Calibration Error. Ví dụ, trong nhóm score `0.9–1.0`, tỷ lệ đúng thực tế chỉ
   70% cho thấy model đang overconfident.
4. Học hàm ánh xạ raw score sang calibrated probability bằng Platt scaling,
   isotonic regression hoặc temperature scaling trên validation set độc lập.
5. Kết hợp calibrated probability với các tín hiệu độc lập như freshness,
   completeness và verification status của dữ liệu thu nhập.
6. Route dựa trên calibrated score và policy/risk level; không route trực tiếp
   bằng con số LLM tự khai báo.
7. Theo dõi drift và recalibrate định kỳ từ quyết định reviewer cùng outcome
   thực tế.

Ví dụ:

```python
raw_confidence = 0.95
calibrated_confidence = calibrator.predict(raw_confidence, action_type)

if income_verified is False:
    calibrated_confidence *= 0.5

if proposed_action == "increase_credit_limit":
    return "policy_override"       # hard rule luôn ưu tiên
if calibrated_confidence >= 0.85:
    return "auto_execute"
return "escalate"
```

Như vậy, confidence trở thành một tín hiệu đã được kiểm chứng bằng dữ liệu thay
vì một lời tự đánh giá của chính model.

## 11. Lỗi thường gặp và cách xử lý

| Lỗi | Nguyên nhân thường gặp | Cách xử lý |
|---|---|---|
| State mất sau interrupt | Không có checkpointer | Compile với `MemorySaver()` |
| Không lấy được pending state | Dùng sai `thread_id` | Dùng cùng config xuyên suốt workflow |
| High-risk action chạy trước review | Interrupt đặt sau execution node | Dùng `interrupt_before` high-risk node |
| Streamlit không resume | Chỉ update state nhưng không invoke | Gọi `update_state`, sau đó `invoke(None, config)` |
| Hard rule bị confidence override | Kiểm tra threshold trước policy | Luôn xét hard policy đầu tiên |
| Audit mất lịch sử | Ghi object mới đè file | Load, append và ghi lại danh sách |


