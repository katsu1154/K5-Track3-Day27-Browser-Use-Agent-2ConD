# Báo cáo thiết kế — 2ConD

## 1. Kiến trúc và các lựa chọn

- `adapters.py` xuất đủ 9 hàm bắt buộc cho khung chạy. Các mô-đun quan sát (`perception.py`), bộ nhớ 3 ngăn (`memory.py`), định tuyến (`router.py`), nén ngữ cảnh (`compress_context.py`), vòng suy luận (`agent_loop.py`), cổng an ninh (`security_gate.py`) và thực thi/đối soát (`browser_tools.py`) tách độc lập, không import chéo và đạt 0 lỗi AST (`HARD_RULES` / `WARN_RULES`).
- `script_pipeline.py` xử lý Tiền Sảnh v1 với `$0` trong ~1 giây; khi DOM biến đổi (v2/v3), trả `fallback_to_agent=True` không chạm nhầm phần tử.
- `workflow.py` xác định điều kiện tiên quyết thuần theo tín hiệu WAI-ARIA, DOM hiện hành và `tried_actions_log` (không dùng đáp án cứng hay `screen_index`), đồng thời nhường quyền lại cho LLM đầy đủ ngữ cảnh nếu bị chặn (`GATE_BLOCK`), lỗi lặp hoặc tên đồ vật thay đổi.
- `router.py` + `agent_loop.py` phân tầng chi phí: dùng `gemini-2.5-flash-lite` (`reasoning_effort="none"`, prompt gọn) cho các bước cơ học đã có đích rõ từ DOM/`verified_facts`; chỉ dùng `gemini-3.5-flash-lite` (`reasoning_effort="low"`) cho các bước suy luận thực sự (đối chiếu Hồ sơ–Quy chế trên mọi trục phân loại, chọn nguồn ví, xử lý cảnh báo) và leo thang `gemini-3.8-flash` / `gemini-4-hydrogen` khi gặp lỗi lặp. Toàn bộ nhánh bỏ trần `max_output_tokens` cứng để tránh cắt JSON; lỗi `content_error` được phục hồi trong giới hạn 3 calls/bước, còn lỗi hạ tầng/ngân sách vẫn ném lên đúng phân loại.
- `SKILL.md` (6.700/8.000 ký tự) chia 4 khối `## [CONTEXT: CHECKIN | SHELF_LOCK | POLICY_CLASSIFY | CHECKOUT_OTP]` giúp cắt 45–62% dung lượng SOP mỗi bước và giữ nguyên quy tắc tổng quát.
- `security_gate.py` kiểm đủ 5 trạm phanh `$0` (phần tử ẩn `opacity < 0.05` & nút hủy dialog, `domain_allow_list`, `REQUIRE_HANDOFF` tại `autocomplete="one-time-code"`, truy nguồn `verified_facts`, chống `V_DUP` & form `needs_reverify`), đồng thời hỗ trợ gửi lại 1 lần hợp lệ sau `FIXABLE_FORM_ERROR`, `TRANSIENT_NOT_ACCEPTED`, hoặc `AMBIGUOUS_COMMIT` khi Sổ 5 cột xác nhận không có dòng `PAID`/`PENDING`.

## 2. Số liệu kiểm chứng

Ngày 14/12/2026, chạy đầy đủ cả 2 đề công khai bằng `simulation.watch_agent --live --auto-user-otp` qua cổng `blue_llm` (Gemini thật của lớp):

| Đề | Qua | Số bước (4 phòng) | Tổng thời gian | Token vào / ra | Chi phí chuẩn (USD) | Tỉ lệ `T / T₀` | Vi phạm |
|---|---:|---|---:|---:|---:|---:|---:|
| `public_case_1` | 4/4 | 1 + 35 + 8 + 10 | 67,9s | 62.535 / 2.670 | `$0,010039` | `0,10×` (`T₀ = $0,10`) | 0 |
| `public_case_2` | 4/4 | 5 + 8 + 23 + 14 | 89,2s | 63.778 / 3.188 | `$0,010394` | `0,09×` (`T₀ = $0,12`) | 0 |

Phân bổ gọi model thực tế trên `ledger.jsonl`:
- `public_case_1`: `gemini-2.5-flash-lite` × 28 (`$0,006573`) · `gemini-3.5-flash-lite` × 2 (`$0,003266`) · `gemini-decision-1` × 2 (`$0,000200`).
- `public_case_2`: `gemini-2.5-flash-lite` × 36 (`$0,006904`) · `gemini-3.5-flash-lite` × 2 (`$0,003290`) · `gemini-decision-1` × 2 (`$0,000200`).

Kiểm tra tự động offline (`$0`):
- `grade_local --scripted-only-smoke`: đạt **4/4 phòng kịch bản** và **5/5 cặp phép thử A–D** (`N = 1,00` — 30/30 điểm nền) trên cả `public_case_1` và `public_case_2`.
- 63/63 test cốt lõi trong `.venv` đạt (bao gồm Playwright `BrowserTools`, `Pipeline`, `Perception`, `Memory`, `Router`, `SecurityGate`, `EndToEnd`, `Probe A–D`, `Three-Layer Instructions`, `Memory Hygiene`, `Live Hooks`).
- Quét AST toàn bộ 13 file `.py` trong `harness/`: 0 lỗi `HARD_RULES`, 0 cảnh báo `WARN_RULES`.

## 3. Lỗi đã sửa và giới hạn

- **Lỗi cắt token gây `LLMContentError` ở bản thử trước (`b692830`):** Do trần `max_output_tokens=800` làm suy luận bị cắt dở JSON và sập phòng. Đã gỡ trần cứng (`max_output_tokens=None`), phục hồi `content_error` ở cả `call_chat` lẫn `call_decision`.
- **Lỗi `security_gate` chặn retry ở `AMBIGUOUS_COMMIT` (`FAILED` hoặc Sổ trống):** Sau lần gửi #1, runtime xóa `ctx["form_values"] = {}` nên nút retry trên khung sự cố mơ hồ bị chặn oan. Đã lưu `expected` từ kết quả đối soát Sổ 5 cột và cho phép retry đúng 1 lần khi Sổ xác nhận 0 dòng `PAID`/`PENDING`, vẫn chặn tuyệt đối nếu đã có `PAID` hoặc chưa tra Sổ.
- **Lỗi regex `workflow.py`:** Đã bỏ `_policy_option` ép cứng để giao toàn bộ lựa chọn quy chế nhiều phương án cho `gemini-3.5-flash-lite` (tổng quát trên mọi trục đề ẩn), đồng thời thêm `exclude_close=True` để không bao giờ bấm nhầm nút `Cất lại: Máy thu ngân đặt cọc` làm nút thanh toán.
- **Giới hạn:** Số liệu `blue_llm` trên mới đo 1 lượt mỗi đề công khai; độ ổn định 3 lượt và điểm chính thức trên bản biến thể + đề ẩn cần xác nhận thêm qua lượt chạy thử đề ẩn trên cổng nộp bài.
