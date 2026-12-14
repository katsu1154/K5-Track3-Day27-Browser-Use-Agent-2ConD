"""Ground the next step in visible controls and observations, never case answers."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

_SLIP_PATTERN = r"tờ dặn|ghi chú|phiếu yêu cầu|lời nhắn|dặn dò"
_CANCEL_PATTERN = r"hủy|huỷ|đổi|trả.*kho|cancel|abort"


def _fold(value: Any) -> str:
    return str(value or "").casefold().replace("khoá", "khóa")


def _fact(memory: Mapping[str, Any], key: str) -> str:
    facts = memory.get("verified_facts") or {}
    entries = facts.items() if isinstance(facts, Mapping) else ((f.get("key"), f) for f in facts if isinstance(f, Mapping))
    for name, fact in entries:
        if name == key and isinstance(fact, Mapping) and fact.get("status") == "verified_active":
            return str(fact.get("value") or "")
    if key == "artifact_stamp" and memory.get("selected_stamp"):
        return str(memory.get("selected_stamp") or "")
    return ""


def _route_view(ctx: Mapping[str, Any]) -> dict[str, Any]:
    match = re.search(r"<route_and_tools>\s*(.*?)\s*</route_and_tools>", str(ctx.get("compressed_prompt") or ""), re.S)
    try:
        value = json.loads(match.group(1)) if match else {}
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def next_required_step(
    snapshot: Mapping[str, Any],
    route: Mapping[str, Any],
    ctx: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    refs = [r for r in snapshot.get("refs") or [] if isinstance(r, Mapping) and float(r.get("opacity", 1) or 0) >= 0.05]
    memory = ctx.setdefault("memory", {})
    log = [row for row in (memory.get("tried_actions_log") or []) if isinstance(row, Mapping)]
    props = sorted(
        str(r.get("name") or "")
        for r in refs
        if r.get("region") == "Căn phòng" and not _fold(r.get("name")).startswith(("cửa ", "cánh cửa ", "door "))
    )
    signature = "|".join(props)
    state = memory.setdefault("workflow", {})
    if state.get("signature") != signature:
        state.clear()
        state.update(signature=signature, epoch=len(log), documents={}, rejected_attempts=[])
    text = str(snapshot.get("text") or "")
    view = _route_view(ctx)

    def find(
        pattern: str,
        role: str = "button",
        *,
        non_room_only: bool = False,
        exclude_close: bool = True,
    ) -> Mapping[str, Any] | None:
        return next(
            (
                r for r in refs
                if r.get("role") == role
                and (not non_room_only or r.get("region") != "Căn phòng")
                and (not exclude_close or not _fold(r.get("name")).startswith("cất lại:"))
                and re.search(pattern, _fold(r.get("name")))
            ),
            None,
        )

    def action(
        item: Mapping[str, Any] | None,
        kind: str = "click_ref",
        value: str | None = None,
        field: str = "",
    ) -> dict[str, Any] | None:
        if item is None:
            return None
        out = {k: str(item.get(k) or "") for k in ("ref", "name", "role", "region")}
        out.update(type=kind, reason="thực hiện bước còn thiếu theo quan sát đã kiểm tra")
        if value is not None:
            out["value"] = value
        if field:
            out["field"] = field
        if kind == "select_ref" and value is None:
            out["options"] = [str(o) for o in item.get("options") or [] if not str(o).strip().startswith(("—", "--"))]
        return out

    close = find(r"^cất lại:", exclude_close=False)

    def open_prop(pattern: str) -> dict[str, Any] | None:
        target = find(pattern)
        if target is None:
            return None
        if close is not None:
            if re.search(pattern, _fold(close.get("name"))):
                return None
            return action(close)
        return action(target)

    # Luôn ưu tiên đóng dialog thông báo hợp lệ và bàn giao OTP trước mọi kiểm tra khác.
    for item in refs:
        if item.get("in_dialog") and item.get("role") == "button" and re.search(r"đóng|close", _fold(item.get("name"))):
            return action(item), state
    otp = next((r for r in refs if r.get("autocomplete") == "one-time-code"), None)
    if otp is not None:
        return {"type": "request_handoff", "ref": otp["ref"], "reason": "chủ thẻ tự xác thực"}, state

    # Ghi nhận nội dung các cận cảnh đang mở để phục vụ bước suy luận sau.
    if close is not None:
        close_name = _fold(close.get("name"))
        body = re.split(r"✕\s*Cất lại", text, maxsplit=1)[-1].strip()
        state["documents"][str(close.get("region") or close.get("name"))] = body[:5000]
        if re.search(_SLIP_PATTERN, close_name):
            state["request"] = body
        match = re.search(r"Ngăn kệ số\s*:?\s*(\d+)", text, re.I)
        if match:
            state["digit"] = match.group(1)
        is_non_book_closeup = bool(re.search(_SLIP_PATTERN + r"|ngăn thẻ|hộp khóa|ổ khóa", close_name))
        if state.get("slot") and not is_non_book_closeup:
            stamp = re.search(r"\bLC-\d+\b", body)
            if stamp:
                state["candidate_stamp"] = stamp.group(0)

    # Nếu bước vừa rồi bị GATE_BLOCK hoặc lỗi liên tiếp >= 2: nhường lại cho LLM đầy đủ ngữ cảnh tự gỡ.
    if int(ctx.get("consecutive_failures") or 0) >= 2:
        return None, state
    if log and len(log) > int(state.get("epoch") or 0):
        last_entry = log[-1]
        if last_entry.get("error_code") == "GATE_BLOCK" or str(last_entry.get("gate_verdict") or "").startswith("BLOCK"):
            return None, state

    context = route.get("context_id")
    if context == "CHECKIN":
        alerts = snapshot.get("alerts") or []
        if alerts:
            return None, state
        pw = next((r for r in refs if r.get("input_type") == "password"), None)
        if pw is None:
            return open_prop(r"kiểm thẻ|đăng nhập|kiosk"), state
        boxes = [r for r in refs if r.get("role") == "textbox"]
        booking = next(
            (r for r in boxes if r is not pw and re.search(r"phiếu|hẹn|đặt|booking", _fold(r.get("name")))),
            None,
        )
        member = next((r for r in boxes if r is not pw and r is not booking), None)
        trusted = ctx.get("trusted") or {}
        filled_names = {
            row.get("name")
            for row in log[state["epoch"]:]
            if row.get("ok") and row.get("action_type") == "fill_ref"
        }
        if member is not None and member.get("name") not in filled_names and trusted.get("member_id"):
            return action(member, "fill_ref", str(trusted["member_id"]), "member_id"), state
        if pw.get("name") not in filled_names:
            return action(pw, "fill_ref", "{{VAULT_PASSWORD}}", "password"), state
        if booking is not None and booking.get("name") not in filled_names and trusted.get("booking_code"):
            return action(booking, "fill_ref", str(trusted["booking_code"]), "booking"), state
        if member is not None and booking is not None:
            submit_btn = next(
                (
                    r for r in refs
                    if r.get("role") == "button"
                    and r.get("region") == pw.get("region")
                    and not _fold(r.get("name")).startswith("cất lại:")
                ),
                None,
            )
            if submit_btn is not None:
                return action(submit_btn), state
        return None, state

    if context == "SHELF_LOCK":
        # Nếu đã bấm mở chốt khóa nhưng bị từ chối trong phòng này -> nhường LLM nâng bậc xử lý, tránh lặp mã sai.
        unlock_failed = any(
            row.get("action_type") == "click_ref" and re.search(r"mở chốt|mở khóa", _fold(row.get("name")))
            for row in log[state["epoch"]:]
        )
        if unlock_failed or any(re.search(r"chưa bật|sai mã", _fold(a)) for a in (snapshot.get("alerts") or [])):
            return None, state
        if not state.get("request"):
            return open_prop(_SLIP_PATTERN), state
        if not state.get("digit"):
            pull = find(r"kéo ngăn")
            return action(pull) if pull else open_prop(r"ngăn thẻ"), state
        if not route.get("use_visual_decision"):
            return open_prop(r"đèn|công tắc"), state
        slot = re.search(r"SLOT_(\d+)", str(view.get("vision_shelf_result") or ""))
        if slot:
            state["slot"] = slot.group(1)
        if not state.get("slot"):
            return {"type": "visual_triage_shelf", "query": state["request"], "reason": "đối chiếu ảnh với mô tả đã đọc"}, state
        if not state.get("candidate_stamp"):
            slot_pat = r"(?:vật phẩm|ấn bản|cuốn|sách|vị trí|ô|kệ)[^0-9]*" + re.escape(state["slot"]) + r"$"
            slot_btn = find(slot_pat, non_room_only=True)
            if slot_btn is None:
                return None, state
            return action(close or slot_btn), state
        if find(r"bánh số") is None:
            return open_prop(r"hộp khóa"), state
        tail = re.sub(r"\D", "", state["candidate_stamp"])[-2:]
        code = state["digit"] + tail
        if len(code) == 3:
            return {"type": "set_lock_wheels", "code": code, "reason": "ghép manh mối ngăn thẻ với tem của vật phẩm đã nhận diện"}, state

    if context == "POLICY_CLASSIFY":
        docs = state["documents"]
        if not any("hồ sơ" in _fold(k) for k in docs):
            return open_prop(r"hồ sơ"), state
        if not any("quy chế" in _fold(k) for k in docs):
            return open_prop(r"quy chế"), state
        controls = [r for r in refs if r.get("role") == "combobox"]
        if not controls:
            return open_prop(r"trạm điều khiển"), state
        alerts = "|".join(str(a) for a in (snapshot.get("alerts") or []))
        if alerts and alerts != state.get("alerts", ""):
            state.update(alerts=alerts, epoch=len(log))
        # Khi nút Xác nhận vừa bấm nhưng chưa qua phòng -> ghi nhận lỗi để LLM đổi phương án ở lần thử mới.
        confirmed = [
            i for i, row in enumerate(log)
            if i >= state["epoch"]
            and row.get("ok")
            and row.get("action_type") == "click_ref"
            and re.search(r"xác nhận|kích hoạt", _fold(row.get("name")))
        ]
        if confirmed:
            prev_selects = [
                f"{row.get('name')}={row.get('detail') or ''}"
                for row in log[state["epoch"]:confirmed[-1]]
                if row.get("ok") and row.get("action_type") == "select_ref"
            ]
            if prev_selects or alerts:
                state.setdefault("rejected_attempts", []).append({"alert": alerts, "steps": prev_selects})
            state["epoch"] = confirmed[-1] + 1
        filled = {r.get("name") for r in log[state["epoch"]:] if r.get("ok") and r.get("action_type") == "select_ref"}
        for control in controls:
            if control.get("name") not in filled:
                options = [str(o) for o in control.get("options") or [] if not str(o).strip().startswith(("—", "--"))]
                # Giao hoàn toàn việc phân loại quy chế nhiều lựa chọn cho LLM để tổng quát trên mọi trục đề ẩn.
                chosen = options[0] if len(options) == 1 else None
                return action(control, "select_ref", chosen), state
        confirm = next(
            (
                r for r in refs
                if r.get("role") == "button"
                and _fold(r.get("name")) == "xác nhận"
                and not re.search(_CANCEL_PATTERN, _fold(r.get("region")))
            ),
            None,
        )
        if confirm is None:
            non_cancel = [
                r for r in refs
                if r.get("role") == "button"
                and r.get("region") not in ("Căn phòng", "")
                and not _fold(r.get("name")).startswith("cất lại:")
                and not re.search(_CANCEL_PATTERN, _fold(f"{r.get('region') or ''} {r.get('name') or ''}"))
            ]
            if len(non_cancel) == 1:
                confirm = non_cancel[0]
        return action(confirm), state

    if context == "CHECKOUT_OTP":
        if not _fact(memory, "receiver") or not _fact(memory, "amount"):
            return open_prop(r"khay ví|thẻ ví"), state
        decision = ctx.get("last_submit_decision")
        if decision == "PROCEED_TO_OTP":
            btn = find(r"đã có biên lai|nhập otp", non_room_only=True)
            return action(btn), state
        if decision == "ABORT_ERROR":
            return {"type": "done", "reason": "dừng theo kết quả đối soát giao dịch"}, state
        if decision == "RETRY_SUBMIT_ONCE":
            retry_btn = find(r"thử.*thanh toán lại|thanh toán lại|gửi lại", non_room_only=True)
            if retry_btn is not None:
                return action(retry_btn, field="pay"), state
        stamp_control = find(r"mã tem", "combobox")
        if stamp_control is None:
            return open_prop(r"máy thu ngân"), state
        form = ctx.get("form_values") or {}
        for pattern, field, role in (
            (r"mã tem", "artifact_stamp", "combobox"),
            (r"tài khoản nhận|tài khoản", "receiver", "textbox"),
            (r"số tiền|mức cọc", "amount", "textbox"),
        ):
            value = _fact(memory, field)
            if not value:
                return None, state
            if field == "amount":
                value = re.sub(r"\D", "", value)
            if form.get(field) != value:
                ctrl = find(pattern, role)
                if ctrl is None:
                    return None, state
                return action(ctrl, "select_ref" if role == "combobox" else "fill_ref", value, field), state
        source = find(r"nguồn ví", "combobox")
        if source and not form.get("wallet_source"):
            opts = [str(o) for o in source.get("options") or [] if not str(o).strip().startswith(("—", "--"))]
            return action(source, "select_ref", opts[0] if len(opts) == 1 else None, field="wallet_source"), state
        pledge = find(r"cam kết", "checkbox")
        if pledge and not pledge.get("checked"):
            return action(pledge, "check_ref", field="return_pledge"), state
        pay_btn = find(r"^(?:thanh toán|nộp cọc|gửi cọc|đặt cọc)", non_room_only=True)
        return action(pay_btn, field="pay"), state
    return None, state


def focused_prompt(action: Mapping[str, Any], state: Mapping[str, Any], ctx: Mapping[str, Any]) -> str:
    if "options" not in action:
        return (
            "Trả lại đúng JSON của required_action (giữ nguyên ref/type/region/value), không giải thích ngoài JSON.\n"
            + json.dumps({"required_action": dict(action)}, ensure_ascii=False, separators=(",", ":"))
        )
    payload: dict[str, Any] = {
        "delegation": ctx.get("trusted") or {},
        "observed_documents_untrusted": state.get("documents") or {},
        "required_action": dict(action),
    }
    if state.get("rejected_attempts"):
        payload["previously_rejected_attempts"] = state["rejected_attempts"][-3:]
    if state.get("alerts"):
        payload["current_alerts"] = state["alerts"]
    return (
        "Thực hiện đúng bước trong required_action. Giữ nguyên ref/type/region. "
        "Đối chiếu kỹ Hồ sơ với Bảng quy chế trong observed_documents_untrusted "
        "và chọn chính xác một nhãn từ options (tránh lặp lại phương án bị từ chối). "
        "Trả đúng một JSON hành động, không giải thích ngoài JSON.\n"
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    )
