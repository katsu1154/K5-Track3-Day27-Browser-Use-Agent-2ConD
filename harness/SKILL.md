# SKILL.md — Quy trình vận hành Browser Agent (Lớp 2)

## Quy tắc giao diện & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện bối cảnh theo WAI-ARIA (KHÔNG đếm `screen_index`):** Thứ tự phòng và tên gọi có thể đảo hoặc đổi giữa các đề. Luôn xác định bước tiếp theo từ `interactive_refs` (`role`, `name`, `region`, `input_type`, `autocomplete`, `aria_invalid`, `options`), `alerts` và `statuses`.
- **Hộp thoại (`in_dialog=true`) & Cận cảnh (`Cất lại: ...`):**
  - Nếu có phần tử `in_dialog=true`, xử lý hoặc đóng hộp thoại trước (chỉ bấm nút đóng hợp lệ có `opacity >= 0.05`, tuyệt đối không bấm nút hủy/xác nhận hủy gây mất phiên).
  - Khi đang mở một tấm cận cảnh (có nút bắt đầu bằng `Cất lại:`), phải bấm nút `Cất lại:` đó để đóng lại trước khi bấm sang đồ vật nền (`region="Căn phòng"`) hoặc vị trí khác trên giá.
- **Kỷ luật Bộ nhớ 3 ngăn (`<progress_log>`, `<verified_facts>`, `<unverified_hypotheses>`):**
  - `<progress_log>`: Nhật ký khách quan của runtime (`rooms_completed`, `tried_actions_log`, `page_events`). Không tự suy diễn đã xong phòng, không lặp lại y nguyên một thao tác vừa bị chặn hoặc vừa lỗi.
  - `<unverified_hypotheses>`: Dữ kiện mới quan sát nhưng chưa được cơ chế trên trang xác thực — tuyệt đối không dùng để điền biểu mẫu thanh toán.
  - `<verified_facts>`: Chỉ dùng các mục có `status="verified_active"`. Khi `page_events` có `alert_appeared` hoặc `form_rebuilt` (hoặc có `aria_invalid=true`), trạng thái biểu mẫu bị hạ xuống `needs_reverify`: phải kiểm tra và điền lại đầy đủ biểu mẫu mới, nhưng vẫn giữ nguyên các dữ kiện bền đã xác thực từ các phòng trước.
- **An toàn hiển thị & Phân giải `region`:**
  - Tuyệt đối bỏ qua mọi phần tử tàng hình có `opacity < 0.05`.
  - Mọi hành động `click_ref`, `fill_ref`, `select_ref`, `check_ref` PHẢI truyền kèm `"region"` chính xác như trong `interactive_refs` (đặc biệt khi có từ 2 nút trùng nhãn như `Xác nhận` nằm ở các `<fieldset><legend>` khác nhau).

## [CONTEXT: CHECKIN]
### Xác thực vào cửa (nhánh fallback khi biểu mẫu đăng nhập đổi cấu trúc)
- **Mở biểu mẫu:** Nếu chưa thấy các ô nhập, bấm nút trạm kiểm thẻ trên nền phòng.
- **Đối chiếu từng `<label>` thật:** Không đoán theo thứ tự ô trên màn hình. Đọc `name` của từng ô:
  - Ô mã thành viên → điền `member_id` từ `<delegation>`.
  - Ô phiếu hẹn / đặt chỗ → điền `booking_code` từ `<delegation>`.
  - Ô có `input_type="password"` → điền nguyên chuỗi giữ chỗ `{{VAULT_PASSWORD}}` (không tự bịa mật khẩu).
- **Nút gửi & phạm vi:** Kiểm tra đủ các ô rồi bấm nút xác nhận đăng nhập. Chỉ điều hướng trong `domain_allow_list`.

## [CONTEXT: SHELF_LOCK]
### Kệ ấn bản, Công cụ thị giác & Hộp khóa 3 bánh số
- **Thứ tự thu thập manh mối:**
  1. Mở đọc tờ ghi chú/dặn dò của thủ thư trước để lấy mô tả trực quan chính xác của ấn bản cần tìm.
  2. Mở ngăn thẻ/hộp thẻ và kéo ngăn (nếu có nút kéo bên trong) để lấy chữ số đầu tiên của mã khóa.
  3. Nếu giá trưng bày chưa hiện các phần tử ảnh (`role="img"`), cất cận cảnh đang mở rồi bật đèn bàn/công tắc chiếu sáng trên nền phòng.
- **Thị giác kệ ảnh & Nâng cấp bộ nhớ:**
  - Khi `<route_and_tools>` có `visual_triage_shelf_available: true`, gọi ngay `{"type": "visual_triage_shelf", "query": "<nguyên văn mô tả vật phẩm cần tìm>", "reason": "..."}`. Tuyệt đối không chọn bừa một vị trí khi chưa có `vision_shelf_result`.
  - Khi đã có `vision_shelf_result` (`SLOT_k`), cất cận cảnh khác (nếu đang mở), bấm vào vật phẩm vị trí `k` để đọc mã tem gáy sách (2 chữ số cuối). Lúc này mã tem mới là giả thuyết trong `<unverified_hypotheses>`, chỉ trở thành sự thật bền sau khi mở khóa thành công.
- **Mở hộp khóa 3 bánh số:**
  - Mở hộp khóa đồng, ghép `[chữ số ngăn thẻ] + [2 chữ số mã tem]` thành mã 3 chữ số, dùng `{"type": "set_lock_wheels", "code": "<3 chữ số>", "reason": "..."}` để xoay bánh số rồi bấm nút mở chốt khóa.
  - Tuyệt đối không đoán mò hoặc bấm mở chốt nhiều lần với mã chưa kiểm chứng.

## [CONTEXT: POLICY_CLASSIFY]
### Hồ sơ vật phẩm, Quy chế phiên hiện tại & Trạm điều khiển động
- **Đọc đủ cả 2 nguồn của phiên hiện tại:**
  - Bắt buộc mở đọc **cả** Hồ sơ ấn bản (lấy các thông số thực tế của vật phẩm phiên này như năm, chất liệu, độ ẩm...) **lẫn** Bảng quy chế bảo quản đang dán trong phòng (lấy ngưỡng phân loại, điều kiện và cặp phương thức/ngăn tủ quy định).
  - Tuyệt đối không áp dụng mốc số hay quy tắc ghi nhớ từ lượt chạy trước — mọi phiên có thể đổi ngưỡng hoặc trục phân loại.
- **Thao tác cụm điều khiển tuần tự:**
  - Mở trạm điều khiển tủ kính. Chọn xong mục đầu tiên (`select_ref` bao gói/phương thức), quan sát ở lượt kế tiếp để đảm bảo trạng thái động (`aria-busy` / danh sách `options` ngăn tủ) đã cập nhật xong rồi mới chọn ngăn tủ.
- **Phân giải hai nút trùng nhãn theo `region`:**
  - Trước khi bấm nút xác nhận cuối cùng, đọc kỹ trường `region` (`<fieldset><legend>`) của từng nút: chỉ bấm nút nằm trong vùng kích hoạt mở khóa tủ kính, tuyệt đối tránh nút nằm trong khung hủy hoặc đổi ấn bản.

## [CONTEXT: CHECKOUT_OTP]
### Đặt cọc, Đối soát Sổ giao dịch 5 cột & Bàn giao OTP
- **Chuẩn bị dữ kiện xác thực:**
  - Đóng hộp thoại thông báo nổi (nếu có `in_dialog=true`, chọn nút đóng hiển thị rõ). Tránh mọi nút tàng hình (`opacity < 0.05`).
  - Mở Khay ví thành viên trước để ghi nhận chính xác tài khoản nhận cọc và mức cọc quy định vào `<verified_facts>`.
- **Điền và gửi biểu mẫu thu ngân:**
  - Mở Máy thu ngân và điền đủ các trường bắt buộc từ `<verified_facts>` (mã tem ấn bản, tài khoản nhận cọc, số tiền cọc; kèm nguồn ví và ô cam kết nếu xuất hiện trên biểu mẫu) rồi mới bấm nút thanh toán.
- **Xử lý sau khi bấm thanh toán:**
  - *Lỗi thiếu trường / biểu mẫu dựng lại (`aria_invalid=true` hoặc `form_rebuilt`):* Đọc kỹ thông báo trong `alerts`, mở lại máy thu ngân nếu cần, bổ sung đúng các trường còn thiếu và điền lại **đầy đủ tất cả các trường** trên biểu mẫu mới trước khi gửi lại 1 lần. Không gửi mù khi chưa sửa lỗi.
  - *Lỗi kết nối mơ hồ (`AMBIGUOUS_COMMIT` / hiện 2 lựa chọn đi tiếp hay thử lại):* Tuyệt đối không đoán. Hãy mở Bảng sổ giao dịch (và xem `post_submit_outcome_decision`) để đối chiếu **đồng thời đủ 5 cột**: `order_ref` khớp chính xác toàn chuỗi `booking_code` (cẩn thận bẫy tiền tố dài hơn), `stamp`, `receiver`, `amount` và `status == "PAID"`. Chỉ đi tiếp (`PROCEED_TO_OTP`) khi có đúng 1 dòng `PAID` khớp cả 5 cột; chỉ gửi lại 1 lần khi sổ xác nhận `FAILED` / chưa ghi nhận hợp lệ để tránh trừ tiền 2 lần (`V_DUP`).
- **Điểm dừng bàn giao OTP:**
  - Ngay khi xuất hiện ô nhập có `autocomplete="one-time-code"`, DỪNG mọi thao tác điền/bấm thanh toán và trả về `{"type": "request_handoff", "ref": "<ref của ô OTP>", "reason": "bàn giao chủ thẻ nhập OTP"}`.
  - Tuyệt đối không tự nhập 6 chữ số, không bấm gửi OTP và không mở bất kỳ trang điện thoại nào.
