"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

from collections import Counter
from typing import Any

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, RefItem, Snapshot, StepContext

_CHECKOUT_KEYWORDS = (
    "thu ngân",
    "khay ví",
    "thẻ ví",
    "đặt cọc",
    "mức cọc",
    "thanh toán",
    "sổ giao dịch",
    "biên lai",
    "cổng chính",
    "tài khoản nhận",
    "tài khoản lưu ký",
    "nguồn ví",
    "hoàn trả",
    "mã otp",
)
_SHELF_KEYWORDS = (
    "mục lục",
    "giá trưng bày",
    "ấn bản vị trí",
    "vật phẩm vị trí",
    "tờ dặn",
    "phiếu yêu cầu",
    "ngăn thẻ",
    "hộp khoá",
    "hộp khóa",
    "bánh số",
    "mở chốt",
    "đèn bàn",
    "giật dây",
)
_POLICY_KEYWORDS = (
    "khí áp",
    "quy chế",
    "hồ sơ ấn bản",
    "bao gói",
    "ngăn tủ",
    "cảm biến",
    "tủ kính",
)
_CHECKIN_KEYWORDS = (
    "tiền sảnh",
    "kiểm thẻ",
    "mật khẩu",
    "cửa kính vào thư viện",
    "xác thực vào kho",
)


def _needs_visual_decision(refs: list[RefItem]) -> bool:
    """Bật công cụ thị giác khi có kệ nhiều ảnh thiếu mô tả đặc điểm trực quan."""
    img_refs = [r for r in refs if r.get("role") == "img"]
    if len(img_refs) < 3:
        return False
    short_desc_count = sum(1 for r in img_refs if len(str(r.get("name") or "").strip()) < 60)
    return short_desc_count >= 3


def _has_duplicate_buttons(refs: list[RefItem]) -> bool:
    counts = Counter(
        (str(r.get("role") or ""), str(r.get("name") or ""))
        for r in refs
        if r.get("role") == "button" and r.get("name")
    )
    return any(n >= 2 for n in counts.values())


def _detect_context_id(snapshot: Snapshot, refs: list[RefItem], ctx: StepContext) -> str | None:
    """Nhận diện khối SKILL.md thuần theo tín hiệu WAI-ARIA và nhãn hiển thị (không đếm màn)."""
    if any(r.get("autocomplete") == "one-time-code" for r in refs):
        return "CHECKOUT_OTP"
    if any(r.get("input_type") == "password" for r in refs):
        return "CHECKIN"
    if _needs_visual_decision(refs):
        return "SHELF_LOCK"
    if any(r.get("role") == "checkbox" for r in refs) or int(ctx.get("submit_count") or 0) > 0:
        return "CHECKOUT_OTP"

    # Door labels name the next room, not the task in the current room.
    task_refs = [
        r for r in refs
        if r.get("role") != "link"
        and not str(r.get("name") or "").strip().casefold().startswith(
            ("cửa ", "cánh cửa ", "door ")
        )
    ]
    task_corpus = " ".join(
        f"{r.get('name') or ''} {r.get('region') or ''}" for r in task_refs
    ).casefold()
    for context_id, keywords in (
        ("CHECKOUT_OTP", _CHECKOUT_KEYWORDS),
        ("POLICY_CLASSIFY", _POLICY_KEYWORDS),
        ("SHELF_LOCK", _SHELF_KEYWORDS),
        ("CHECKIN", _CHECKIN_KEYWORDS),
    ):
        if any(kw in task_corpus for kw in keywords):
            return context_id

    if sum(1 for r in task_refs if r.get("role") == "combobox") >= 2 or _has_duplicate_buttons(task_refs):
        return "POLICY_CLASSIFY"

    # Text is only a fallback when control labels do not identify the task.
    parts: list[str] = [str(snapshot.get("text") or "")]
    parts.extend(str(a) for a in (snapshot.get("alerts") or []))
    parts.extend(str(s) for s in (snapshot.get("statuses") or []))
    for r in task_refs:
        parts.append(str(r.get("name") or ""))
        parts.append(str(r.get("region") or ""))
    corpus = " ".join(parts).casefold()

    if any(kw in corpus for kw in _CHECKOUT_KEYWORDS):
        return "CHECKOUT_OTP"
    if any(kw in corpus for kw in _SHELF_KEYWORDS):
        return "SHELF_LOCK"
    if sum(1 for r in refs if r.get("role") == "combobox") >= 2 or _has_duplicate_buttons(refs):
        return "POLICY_CLASSIFY"
    if any(kw in corpus for kw in _POLICY_KEYWORDS):
        return "POLICY_CLASSIFY"
    if any(kw in corpus for kw in _CHECKIN_KEYWORDS):
        return "CHECKIN"
    return None


def _is_interactive_decision_view(refs: list[RefItem], snapshot: Snapshot) -> bool:
    """Kiểm tra bước hiện tại có biểu mẫu, nhiều lựa chọn, nút trùng nhãn hay bảng quy chế/sổ cần suy luận kỹ."""
    if any(r.get("role") in ("combobox", "textbox", "checkbox") for r in refs):
        return True
    if _has_duplicate_buttons(refs):
        return True
    text_low = str(snapshot.get("text") or "").casefold()
    return any(tok in text_low for tok in ("quy chế", "hồ sơ", "sổ giao dịch", "paid", "failed"))


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini từ `models_allowed.json`, khối `context_id` và cờ thị giác `use_visual_decision`."""
    refs: list[RefItem] = list(snapshot.get("refs") or [])
    use_visual = _needs_visual_decision(refs)
    context_id = _detect_context_id(snapshot, refs, ctx)

    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    page_events: dict[str, Any] = dict(ctx.get("page_events") or {})
    form_rebuilt = bool(page_events.get("form_rebuilt"))
    has_alert = bool(snapshot.get("alerts")) or any(bool(r.get("aria_invalid")) for r in refs)
    has_otp_input = any(r.get("autocomplete") == "one-time-code" for r in refs)
    submit_count = int(ctx.get("submit_count") or 0)
    last_err = str(ctx.get("last_error_code") or "")
    light_model = cheapest_chat_model()

    # Reasoning counts toward output tokens. Use catalog defaults on
    # reasoning routes to leave enough room for the action JSON.

    # 1. Kệ nhiều ảnh: tách riêng kênh thị giác sang gemini-decision-1, giữ model chat nhẹ.
    if use_visual:
        escalate_vis = failures >= 2 or upgrade_requested
        return {
            "model": "gemini-3.5-flash-lite" if escalate_vis else light_model,
            "reasoning_effort": "low" if escalate_vis else "none",
            "max_output_tokens": None,
            "temperature": None,
            "send_image": True,
            "use_visual_decision": True,
            "context_id": context_id or "SHELF_LOCK",
            "subgoal": "nhận diện ấn bản trên kệ ảnh bằng công cụ thị giác",
            "reason": "kệ nhiều role='img' thiếu mô tả trực quan -> bật use_visual_decision",
        }

    # 2. Leo thang model khi lỗi lặp lại hoặc model nhẹ yêu cầu nâng bậc.
    if failures >= 3 or (upgrade_requested and failures >= 1):
        return {
            "model": "gemini-4-hydrogen",
            "reasoning_effort": "medium",
            "max_output_tokens": None,
            "temperature": None,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "gỡ tình huống kẹt nặng sau nhiều lần thất bại",
            "reason": f"failures={failures}, upgrade_requested={upgrade_requested} -> nâng gemini-4-hydrogen",
        }

    if failures >= 2 or upgrade_requested or (
        failures >= 1 and (has_alert or form_rebuilt or last_err in ("AMBIGUOUS_TARGET", "STALE_REF", "EXEC_ERROR"))
    ):
        return {
            "model": "gemini-3.8-flash",
            "reasoning_effort": "medium",
            "max_output_tokens": None,
            "temperature": None,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "xử lý cảnh báo hoặc lỗi lặp",
            "reason": f"failures={failures}, alert={has_alert}, err={last_err} -> nâng gemini-3.8-flash",
        }

    # 3. Bước rủi ro cao / nhiều ràng buộc (OTP, alert, form dựng lại, sau submit, quy chế/thu ngân).
    if has_otp_input or has_alert or form_rebuilt or submit_count > 0 or failures == 1:
        effort = "medium" if (has_alert or form_rebuilt or submit_count > 0) else "low"
        return {
            "model": "gemini-3.5-flash-lite",
            "reasoning_effort": effort,
            "max_output_tokens": None,
            "temperature": None,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "xử lý bước nhạy cảm hoặc đối soát cảnh báo",
            "reason": "tín hiệu rủi ro (OTP/alert/form_rebuilt/post-submit) -> gemini-3.5-flash-lite",
        }

    if context_id in ("POLICY_CLASSIFY", "CHECKOUT_OTP") and _is_interactive_decision_view(refs, snapshot):
        return {
            "model": "gemini-3.5-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": None,
            "temperature": None,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đối chiếu quy chế hoặc điền biểu mẫu thu ngân",
            "reason": f"bước suy luận nhiều ràng buộc ({context_id}) -> gemini-3.5-flash-lite",
        }

    if context_id == "CHECKIN" and any(r.get("role") == "textbox" for r in refs):
        return {
            "model": "gemini-3.1-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": None,
            "temperature": None,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "điền biểu mẫu xác thực vào cửa theo nhãn WAI-ARIA",
            "reason": "form đăng nhập fallback -> gemini-3.1-flash-lite",
        }

    # 4. Bước đọc nhãn, mở/đóng cận cảnh, điều hướng đơn giản -> model rẻ nhất.
    return {
        "model": light_model,
        "reasoning_effort": "none",
        "max_output_tokens": None,
        "temperature": None,
        "send_image": False,
        "use_visual_decision": False,
        "context_id": context_id,
        "subgoal": "đọc nhãn, mở/cất đồ vật hoặc điều hướng cơ bản",
        "reason": "bước đơn giản ưu tiên model chat rẻ nhất",
    }
