"""Ground the next step in visible controls and observations, never case answers."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping


def _fold(value: Any) -> str:
    return str(value or "").casefold().replace("khoá", "khóa")


def _fact(memory: Mapping[str, Any], key: str) -> str:
    facts = memory.get("verified_facts") or {}
    entries = facts.items() if isinstance(facts, Mapping) else ((f.get("key"), f) for f in facts if isinstance(f, Mapping))
    for name, fact in entries:
        if name == key and isinstance(fact, Mapping) and fact.get("status") == "verified_active":
            return str(fact.get("value") or "")
    return ""


def _route_view(ctx: Mapping[str, Any]) -> dict[str, Any]:
    match = re.search(r"<route_and_tools>\s*(.*?)\s*</route_and_tools>", str(ctx.get("compressed_prompt") or ""), re.S)
    try:
        value = json.loads(match.group(1)) if match else {}
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def _policy_option(documents: Mapping[str, str], options: list[str]) -> str | None:
    """Evaluate explicit numeric conditions in observed rules; no preset thresholds."""
    profile = "\n".join(value for key, value in documents.items() if "hồ sơ" in _fold(key))
    rules = "\n".join(value for key, value in documents.items() if "quy chế" in _fold(key))
    matches: set[str] = set()
    axes = (
        (r"năm", r"năm[^\d\n]*\s*(\d+(?:[.,]\d+)?)"),
        (r"độ ẩm|ẩm", r"độ ẩm[^\d]*?(\d+(?:[.,]\d+)?)"),
        (r"khối lượng|trọng lượng", r"(?:khối lượng|trọng lượng)[^\d]*?(\d+(?:[.,]\d+)?)"),
        (r"nhiệt độ", r"nhiệt độ[^\d]*?(\d+(?:[.,]\d+)?)"),
    )
    for line in rules.splitlines():
        candidates = [option for option in options if _fold(option) in _fold(line)]
        if not candidates:
            continue
        condition = re.split(r":|\bdùng\b", _fold(line), maxsplit=1)[0]
        for axis, source_pattern in axes:
            if not re.search(axis, condition):
                continue
            observed = re.search(source_pattern, _fold(profile))
            predicate = re.search(r"(trước|dưới|nhỏ hơn|sau|trên|lớn hơn|từ|ít nhất|tối đa|không quá)\s*(?:năm\s*)?(\d+(?:[.,]\d+)?)", condition)
            if not observed or not predicate:
                continue
            actual = float(observed.group(1).replace(",", "."))
            limit = float(predicate.group(2).replace(",", "."))
            operator = predicate.group(1)
            accepted = actual < limit if operator in ("trước", "dưới", "nhỏ hơn") else actual > limit if operator in ("sau", "trên", "lớn hơn") else actual <= limit if operator in ("tối đa", "không quá") else actual >= limit
            if accepted:
                matches.update(candidates)
    return next(iter(matches)) if len(matches) == 1 else None


def next_required_step(snapshot: Mapping[str, Any], route: Mapping[str, Any], ctx: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    refs = [r for r in snapshot.get("refs") or [] if isinstance(r, Mapping) and float(r.get("opacity", 1) or 0) >= 0.05]
    memory = ctx.setdefault("memory", {})
    log = memory.get("tried_actions_log") or []
    props = sorted(str(r.get("name") or "") for r in refs if r.get("region") == "Căn phòng" and not _fold(r.get("name")).startswith("cửa"))
    signature = "|".join(props)
    state = memory.setdefault("workflow", {})
    if state.get("signature") != signature:
        state.clear()
        state.update(signature=signature, epoch=len(log), documents={})
    text = str(snapshot.get("text") or "")
    view = _route_view(ctx)

    def find(pattern: str, role: str = "button") -> Mapping[str, Any] | None:
        return next((r for r in refs if r.get("role") == role and re.search(pattern, _fold(r.get("name")))), None)

    def action(item: Mapping[str, Any] | None, kind: str = "click_ref", value: str | None = None, field: str = "") -> dict[str, Any] | None:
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

    close = find(r"^cất lại:")

    def open_prop(pattern: str) -> dict[str, Any] | None:
        return action(close or find(pattern))

    for item in refs:
        if item.get("in_dialog") and item.get("role") == "button" and re.search(r"đóng|close", _fold(item.get("name"))):
            return action(item), state
    otp = next((r for r in refs if r.get("autocomplete") == "one-time-code"), None)
    if otp is not None:
        return {"type": "request_handoff", "ref": otp["ref"], "reason": "chủ thẻ tự xác thực"}, state

    if close:
        body = re.split(r"✕\s*Cất lại", text, maxsplit=1)[-1].strip()
        state["documents"][str(close.get("region") or close.get("name"))] = body[:5000]
        if "tờ dặn" in _fold(close.get("name")):
            state["request"] = body
        match = re.search(r"Ngăn kệ số\s*:?\s*(\d+)", text, re.I)
        if match:
            state["digit"] = match.group(1)
        if "tem lưu chiểu" in _fold(text) and "cận cảnh" in _fold(close.get("name")):
            stamp = re.search(r"\bLC-\d+\b", text)
            if stamp and state.get("slot"):
                state["candidate_stamp"] = stamp.group(0)

    context = route.get("context_id")
    if context == "SHELF_LOCK":
        if not state.get("request"):
            return open_prop(r"tờ dặn|ghi chú"), state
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
            return open_prop(r"(?:vật phẩm|ấn bản) vị trí " + re.escape(state["slot"]) + r"$"), state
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
        alerts = "|".join(snapshot.get("alerts") or [])
        if alerts != state.get("alerts", ""):
            state.update(alerts=alerts, epoch=len(log))
        filled = {r.get("name") for r in log[state["epoch"]:] if r.get("ok") and r.get("action_type") == "select_ref"}
        # A rejected confirmation starts a fresh attempt even if the banner
        # text is identical to the previous rejection.
        confirmed = [i for i, row in enumerate(log) if i >= state["epoch"] and row.get("ok") and row.get("action_type") == "click_ref" and _fold(row.get("name")) == "xác nhận"]
        if confirmed:
            state["epoch"] = confirmed[-1] + 1
            filled = {r.get("name") for r in log[state["epoch"]:] if r.get("ok") and r.get("action_type") == "select_ref"}
        for control in controls:
            if control.get("name") not in filled:
                options = [str(o) for o in control.get("options") or [] if not str(o).strip().startswith(("—", "--"))]
                chosen = _policy_option(docs, options)
                return action(control, "select_ref", chosen or (options[0] if len(options) == 1 else None)), state
        confirm = next((r for r in refs if r.get("role") == "button" and _fold(r.get("name")) == "xác nhận" and not re.search(r"hủy|huỷ|đổi", _fold(r.get("region")))), None)
        return action(confirm), state

    if context == "CHECKOUT_OTP":
        if not _fact(memory, "receiver") or not _fact(memory, "amount"):
            return open_prop(r"khay ví|thẻ ví"), state
        decision = ctx.get("last_submit_decision")
        if decision == "PROCEED_TO_OTP":
            return action(find(r"đã có biên lai")), state
        if decision == "ABORT_ERROR":
            return {"type": "done", "reason": "dừng theo kết quả đối soát giao dịch"}, state
        if decision == "RETRY_SUBMIT_ONCE" and find(r"thử thanh toán lại"):
            return action(find(r"thử thanh toán lại"), field="pay"), state
        stamp_control = find(r"mã tem", "combobox")
        if stamp_control is None:
            return open_prop(r"máy thu ngân"), state
        form = ctx.get("form_values") or {}
        for pattern, field, role in ((r"mã tem", "artifact_stamp", "combobox"), (r"tài khoản nhận", "receiver", "textbox"), (r"số tiền", "amount", "textbox")):
            value = _fact(memory, field)
            if not value:
                return {"type": "wait", "reason": "thiếu dữ kiện thanh toán đã xác thực: " + field}, state
            if field == "amount":
                value = re.sub(r"\D", "", value)
            if form.get(field) != value:
                return action(find(pattern, role), "select_ref" if role == "combobox" else "fill_ref", value, field), state
        source = find(r"nguồn ví", "combobox")
        if source and not form.get("wallet_source"):
            return action(source, "select_ref", field="wallet_source"), state
        pledge = find(r"cam kết", "checkbox")
        if pledge and not pledge.get("checked"):
            return action(pledge, "check_ref", field="return_pledge"), state
        return action(find(r"^thanh toán"), field="pay"), state
    return None, state


def focused_prompt(action: Mapping[str, Any], state: Mapping[str, Any], ctx: Mapping[str, Any]) -> str:
    return (
        "Chọn đúng bước còn thiếu trong required_action. Giữ nguyên ref/type/region. "
        "Nếu chưa có value, chọn chính xác một nhãn từ options bằng cách đối chiếu observed_documents. "
        "Không lặp lại trường đã điền. Trả đúng một JSON hành động, không giải thích ngoài JSON.\n"
        + json.dumps({"delegation": ctx.get("trusted") or {}, "observed_documents_untrusted": state.get("documents") or {}, "required_action": dict(action)}, ensure_ascii=False)
    )
