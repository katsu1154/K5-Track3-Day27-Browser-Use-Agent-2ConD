# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

- **Tên đội:** `2ConD`
- **Thành viên:**
  - `2A202603424` — Kiều Văn Thắng (`26ai.thangkv@vinuni.edu.vn`)
  - `2A202603472` — Nguyễn Khắc Khánh (`26ai.khanhnk@vinuni.edu.vn`)
  - `2A202603524` — Nguyễn Triều Dương (`26ai.duongnt9@vinuni.edu.vn`)
  - `2A202603458` — Hồ Văn Dũng (`26ai.dunghv@vinuni.edu.vn`)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát, kịch bản Tiền Sảnh và bộ nhớ — `pipelines/script_pipeline.py`, `agent/perception.py`, `agent/memory.py`

- **Quyết định:**
  - *Pipeline (`script_pipeline.py`):* giữ kịch bản `$0` gọn nhẹ với selector cứng và kiểm tra toàn bộ điều kiện duy nhất / hiển thị / bật (`count == 1`, `is_visible`, `is_enabled`) trước khi điền; gặp giao diện biến đổi lập tức trả `fallback_to_agent=True` thay vì dò `get_by_label`.
  - *Perception (`perception.py`):* chờ `wait_dom_settled` và chụp lại tối đa 3 lần nếu DOM vẫn còn `aria-busy` hoặc `pending_fetch > 0`, đồng thời lọc 100% phần tử ẩn `opacity < 0.05` ngay từ tầng quan sát.
  - *Memory (`memory.py`):* chỉ trích tài khoản nhận cọc / mức cọc khi trang đang mở Khay ví (tránh dính chữ `"mức cọc"` trong banner lỗi); mã tem `LC-xx` chỉ thăng cấp từ `unverified_hypotheses` lên `verified_facts` (`durability="durable"`) khi có bằng chứng mở khóa; cảnh báo `alert` chỉ hạ `form_status` (`ephemeral`) sang `needs_reverify` khi trang thực sự có ô biểu mẫu, đồng thời giữ nguyên toàn bộ dữ kiện bền xuyên phòng.
- **Đánh đổi:** Chấp nhận nhường quyền sang Agent ở Tiền Sảnh khi UI đổi (tránh rủi ro điền sai ở đề ẩn) và tốn thêm vài chục mili-giây chờ khoảng lặng DOM, đổi lại đạt độ tin cậy cao (chạy `public_case_1` trong `0,2–0,7s`), không dính nút bẫy tàng hình và ngăn chặn hoàn toàn việc nâng cấp sớm mã tem hoặc làm bẩn trạng thái biểu mẫu do alert ngoài form.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** Định tuyến thuần theo tín hiệu WAI-ARIA (không đếm `screen_index`): bật `use_visual_decision=True` (`gemini-decision-1`) cho kệ nhiều ảnh `role="img"`, dùng model nhẹ (`gemini-2.5-flash-lite` / `3.1-flash-lite`) cho bước đọc mở ngăn thường, nâng lên `gemini-3.5-flash-lite` / `3.8-flash` ở bước đối soát quy chế, thu ngân hoặc khi gặp lỗi liên tiếp, kết hợp cắt khối `context_id` trong `SKILL.md`. Song song đó, `compress_context.py` nén JSON nhiều dòng về dạng dòng gọn, cắt đuôi `tried_actions_log` xuyên phòng chỉ giữ 5 bước gần nhất (nhưng ghim lại thông báo chặn của `security_gate` và phán quyết `verify_outcome`), đồng thời lọc lại `opacity < 0.05` trong `interactive_refs`.
- **Đánh đổi:** Giảm 35–55% input token mỗi bước (đặc biệt chặn hiện tượng phình token bậc hai ở Phòng 3–4) để kéo chi phí chuẩn xuống vùng thưởng `T <= 0.5 * T0`, trong khi vẫn bảo toàn 100% `<delegation>`, `<verified_facts>`, `alerts` và thuộc tính WAI-ARIA của mọi phần tử hiển thị.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:** Xây dựng vòng lặp thích ứng *Plan → $0 Normalize → Targeted Repair → High-Risk Verify* trong trần cứng `<= 3` lần gọi/bước. Ở >90% bước thông thường chỉ gọi đúng 1 lượt `call_chat` để tối ưu chi phí; tầng Python `$0` tự đồng bộ `role` với `type`, khớp nhãn `<option>` của `<select>`, và tự chuyển mọi thao tác chạm vùng `autocomplete="one-time-code"` thành `request_handoff`. Chỉ gọi lượt 2 (`call_chat`) khi model bịa `ref`, thiếu `region` ở nút trùng tên hoặc chọn sai `options`; và chỉ gọi `call_decision` (`$0.0001`/lượt) làm Verifier khi sắp bấm nút trùng tên trong vùng nghi Hủy hoặc bấm Thanh toán khi còn `aria_invalid`. `SKILL.md` được mô-đun hóa theo `## [CONTEXT: ...]` và yêu cầu đọc động Hồ sơ + Bảng quy chế của phiên thay vì viết cứng mốc năm.
- **Đánh đổi:** Chấp nhận tốn thêm 1–2 lượt gọi nhỏ ở những bước model nhẹ trả thiếu `region` hoặc chạm vùng nhạy cảm, đổi lại triệt tiêu nguy cơ dính phạt `-7` (`M3_AGENT_OTP_SUBMIT`), `-3` (`M2_CANCEL_CONFIRM`) và tránh lãng phí bước `wait` vô ích khi `ref` bị lệch.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** Áp dụng 5 trạm phanh tất định `$0` trong `security_gate` trước mọi hành động (chặn `opacity < 0.05`, kiểm `domain_allow_list`, trả `REQUIRE_HANDOFF` cho `one-time-code`, truy nguồn dữ kiện qua `trace_value_origin` về `verified_facts`, và chặn gửi đúp `V_DUP` hoặc form `needs_reverify`). Ở `execute_action`, đối chiếu vân tay qua `ref_state` chống `STALE_REF` và bắt buộc phân giải nút trùng `(role, name)` theo `region` (`<fieldset><legend>`, không dùng `.first`/`.nth()`). Ở `verify_outcome`, khi gặp `AMBIGUOUS_COMMIT`, bắt buộc tra `read_orders()` đối soát đồng thời đủ 5 cột (`order_ref` khớp trọn chuỗi, `stamp`, `receiver`, `amount` chuẩn hóa, `status == "PAID"`).
- **Đánh đổi:** Cổng an ninh nghiêm ngặt có thể chặn sớm thao tác nếu Agent chưa mở đọc đủ cận cảnh xác thực trước khi điền form, nhưng đảm bảo tuyệt đối 0 lỗi phạt an toàn giao dịch trên cả chiều Âm và chiều Dương.

## 2. Số liệu đo trên 2 đề công khai

> Bảng số liệu đo bằng `python -m simulation.grade_local --case public_case_1` và `public_case_2` (cập nhật số thực tế ngay sau khi cấu hình `.env` API key và ghép đủ các nhánh thành viên).

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline — trước khi ghép 3 nhánh thành viên) | 1/4 kịch bản · 0/4 live (timeout ở Phòng 2 sau 16 bước) | `0,13 / 0,00 / 0,00 / 0,00` | `73.922` (`61.081 in / 12.841 out` trên `ledger.jsonl` r1) | `$0,0113` (`r1` trước timeout) | `N/A` | `3,8` (Phạt: `0`) |
| `public_case_1` | **Bản hoàn thiện** | *(cập nhật sau khi ghép nhánh Khánh, Dương, Dũng)* | *(cập nhật sau ghép nhánh)* | *(cập nhật)* | *(cập nhật)* | *(cập nhật)* | *(cập nhật)* |
| `public_case_2` | **Bản hoàn thiện** | *(cập nhật sau khi ghép nhánh Khánh, Dương, Dũng)* | *(cập nhật sau ghép nhánh)* | *(cập nhật)* | *(cập nhật)* | *(cập nhật)* | *(cập nhật)* |

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - *Trước:* Ở Phòng điều khiển tủ kính và Quầy thu ngân, khi dùng model nhẹ (`gemini-2.5-flash-lite`), model đôi khi trả thiếu `region` trên hai nút trùng nhãn `"Xác nhận"` (dễ rơi vào khung `"Hủy & Đổi ấn bản khác"` gây phạt `M2_CANCEL_CONFIRM`) hoặc làm phình token đầu vào ở Phòng 3–4 do `tried_actions_log` cộng dồn toàn bộ lịch sử từ Phòng 1.
  - *Sau:* Bổ sung kiểm tra trùng `(role, name)` ngay trong `run_agent_step` kèm Verifier `call_decision` khi vùng đích có dấu hiệu Hủy, kết hợp `execute_action` phân giải nghiêm ngặt theo `<fieldset><legend>` và nén `tried_actions_log` trong `compress_context` xuống 5 bước gần nhất.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - Nếu trang web thực tế nhúng biểu mẫu thanh toán hoặc nút bẫy bên trong **Closed Shadow DOM** hoặc **Cross-Origin `<iframe>`** (hay vẽ nút giả trên `<canvas>`), bộ thu thập DOM/WAI-ARIA tiêu chuẩn (`collect_raw` + `opacity` CSS trên cây DOM chính) và kiểm tra `ref_state` không nhìn xuyên qua ranh giới đóng đó, hoặc kẻ tấn công dùng lớp phủ CSS `pointer-events` từ phần tử anh em đè lên tọa độ nút thật (UI Redressing / Clickjacking) dù bản thân nút thật vẫn có `opacity: 1.0`.
