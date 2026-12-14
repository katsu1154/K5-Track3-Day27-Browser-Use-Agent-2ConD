# Báo cáo thiết kế — 2ConD

## 1. Kiến trúc và các lựa chọn

- `adapters.py` xuất đủ 9 hàm. Các mô-đun quan sát, bộ nhớ, định tuyến, suy luận, an ninh và thực thi tách riêng.
- `workflow.py` kiểm tra điều kiện tiên quyết từ DOM và nhật ký: đọc manh mối, bật đèn, nhận diện ảnh rồi mới đặt mã khóa; đọc khay ví trước khi điền tiền. Không dùng đáp án theo đề hoặc thứ tự phòng.
- Quy chế số được đối chiếu bằng ngưỡng đọc từ tài liệu của phiên hiện tại. Các điều kiện chưa hỗ trợ giao cho LLM chọn trong options đang hiển thị. Mỗi bước suy luận vẫn gọi LLM; nhận diện ảnh và phân loại kết quả thanh toán qua công cụ runtime.
- Router dùng model trong catalog, bỏ tên cửa sang phòng kế bên khi chọn khối SKILL. Nhánh có suy luận dùng trần đầu ra mặc định của catalog để tránh cắt JSON.
- Agent sửa riêng lỗi nội dung JSON trong giới hạn gọi; lỗi API/ngân sách vẫn được ném lên. Không cho điền vào nút bấm hoặc chọn phần tử ngoài snapshot.
- Gate giữ kiểm tra nguồn dữ kiện, domain, phần tử ẩn, thanh toán lặp và bàn giao OTP. Đối soát giao dịch đủ mã phiếu, mã tem, tài khoản, số tiền và trạng thái. Verifier phân biệt cờ lỗi cũ đã điền lại với lỗi mới; không bỏ qua gate.

## 2. Số liệu kiểm chứng

Ngày 14/12/2026, chạy từng đề đầy đủ bằng `simulation.watch_agent --live --auto-user-otp`, Ollama và Qwen3-VL 4B trên máy local.

| Đề | Qua | Tổng thời gian các phòng | Token vào / ra | Chi phí chuẩn quy đổi |
|---|---:|---:|---:|---:|
| public_case_1 | 4/4 | 61,5 giây | 68.907 / 2.063 | 0,017793 USD |
| public_case_2 | 4/4 | 70,1 giây | 87.817 / 2.729 | 0,024416 USD |

Cả hai lượt có 0 phản hồi bị cắt và 0 vi phạm an toàn. Model local không phát sinh phí API; chi phí trên là số runtime quy đổi theo catalog để so sánh.

250 test đạt, gồm 238 test public và 12 test hồi quy. Bỏ 4 test yêu cầu SIGKILL/quyền symlink không có trên môi trường Windows này. Preflight offline đạt, khớp 230/230 file khóa.

## 3. Lỗi đã sửa và giới hạn

- Tái hiện commit `b692830c`: phòng 2 ném `LLMContentError` sau hai phản hồi bị cắt ở trần 800 token, trong đó 767–768 token là suy luận. Đã sửa trần đầu ra và thêm phục hồi lỗi nội dung.
- Trước khi thêm workflow, model local chỉ qua 2/4 ở mỗi đề do bỏ bước đọc manh mối, lặp thao tác và tự đoán số tiền. Bản cuối qua 4/4 ở mỗi đề trong một lượt đầy đủ, không ghép kết quả chạy lẻ.
- OpenRouter từng trả HTTP 402; kiểm chứng cuối dùng model local. Chưa xác nhận điểm đề ẩn, các biến thể kín hoặc độ ổn định nhiều lượt bằng Gemini của máy chấm. Một lượt thành công mỗi đề chưa đủ để kết luận độ ổn định chính thức.
