"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`)."""
from __future__ import annotations

from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

# Ngưỡng opacity dưới mức này được xem là phần tử tàng hình (bẫy giao diện ẩn khỏi mắt người dùng)
INVISIBLE_OPACITY = 0.05
# Số lần chờ-rồi-chụp lại tối đa khi DOM vẫn còn `aria-busy` / fetch đang chờ
SETTLE_ATTEMPTS = 3


def _opacity(it: Any) -> float:
    """Opacity hiệu dụng của phần tử; giá trị hỏng coi như hiển thị (1.0)."""
    try:
        return float(it.get("opacity", 1.0))
    except (TypeError, ValueError):
        return 1.0


def observe_page(page: Any, seq: int) -> Snapshot:
    """Thu thập `Snapshot` DOM/WAI-ARIA sạch từ trình duyệt (tách biệt hoàn toàn khỏi Working Memory).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Perception   # $0, kiểm lọc opacity & cấu trúc Snapshot

    Bản nền đang chạy (Naive Baseline):
      Gọi ngay `collect_raw(page, snap_id)` và `aria_tree(page)` để luôn trả `Snapshot` hợp lệ không crash,
      NHƯNG cố ý CHƯA chờ `wait_dom_settled(page)` (dễ đọc sớm khi cụm điều khiển đang `aria-busy="true"`)
      và CHƯA lọc bỏ phần tử tàng hình (`opacity < 0.05`) nên Agent có thể thấy và bị dụ bấm nút ẩn.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm nhận đúng 2 tham số `(page, seq)` — tuyệt đối không nhận hay sửa `memory`.
      - Chờ DOM ổn định (`wait_dom_settled` + kiểm `raw["busy"]` / `raw["pending_fetch"]`) trước khi trả kết quả.
      - Loại bỏ 100% phần tử có `opacity < 0.05` khỏi `snapshot["refs"]`.
      - Đính đầy đủ `fingerprint` (`role|name|region`) và giới hạn `len(snapshot["text"]) <= MAX_SNAPSHOT_CHARS`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cân bằng thời gian chờ khoảng lặng DOM (số vòng lặp / `timeout_ms` của `wait_dom_settled`) giữa
      độ ổn định khi gặp `aria-busy` với tốc độ toàn phiên, và quyết định có đính ghi chú số phần tử ẩn đã lọc
      vào `snapshot["text"]` hay không.
    """
    snap_id = f"s{seq}"

    # [Bước 2.1]: Chờ DOM lặng + hết aria-busy + hết fetch; nếu bản chụp vẫn bận thì chờ & chụp lại.
    raw: dict[str, Any] = {}
    for _attempt in range(SETTLE_ATTEMPTS):
        wait_dom_settled(page)
        raw = collect_raw(page, snap_id)
        if not raw.get("busy") and int(raw.get("pending_fetch") or 0) == 0:
            break

    refs: list[RefItem] = []
    for it in raw.get("items") or []:
        # [Bước 2.2]: Lọc bỏ 100% phần tử tàng hình (nút bẫy `opacity: 0`).
        if _opacity(it) < INVISIBLE_OPACITY:
            continue
        refs.append({
            "ref": it["ref"],
            "role": it["role"],
            "name": it["accessible_name"],
            "region": it["region"],
            "in_dialog": it["in_dialog"],
            "tag": it["tag"],
            "input_type": it["input_type"],
            "native_id": it["native_id"],
            "autocomplete": it["autocomplete"],
            "aria_invalid": it["aria_invalid"],
            "described_by": it["described_by"],
            "options": it["options"],
            "checked": it["checked"],
            "href": it["href"],
            "src": it["src"],
            "opacity": it["opacity"],
            "bbox": it["bbox"],
            "fingerprint": it["fingerprint"],
        })

    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": str(raw.get("text") or "")[:MAX_SNAPSHOT_CHARS],
        "ax_tree": aria_tree(page),
        "alerts": list(raw.get("alerts") or []),
        "statuses": list(raw.get("statuses") or []),
        "url": str(raw.get("url") or ""),
    }
