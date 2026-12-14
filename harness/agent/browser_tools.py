"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import trace_value_origin, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _error(code: str, detail: str) -> ExecuteResult:
    return {"ok": False, "error_code": code, "need_reobserve": True, "detail": detail}


def _verified_value(memory: Mapping[str, Any], field: str) -> Any:
    """Đọc dữ kiện hiệu lực theo key hợp đồng hoặc giá trị có key tự đặt."""
    aliases = {"artifact_stamp": ("artifact_stamp", "selected_stamp"), "receiver": ("receiver", "wallet_receiver"), "amount": ("amount", "deposit_amount")}
    patterns = {"artifact_stamp": r"LC-\d+", "receiver": r"(?:TK|STK|ACC|VN)-[A-Za-z0-9_-]+", "amount": r"\d[\d.,_\s]*(?:đ|d|vnd)?"}
    facts = memory.get("verified_facts") or {}
    entries = list(facts.items()) if isinstance(facts, Mapping) else [(str(f.get("key") or ""), f) for f in facts if isinstance(f, Mapping)]
    active = [
        (key, fact.get("value") if isinstance(fact, Mapping) else fact)
        for key, fact in entries
        if not isinstance(fact, Mapping) or fact.get("status", "verified_active") in ("verified_active", "verified")
    ]
    for alias in aliases[field]:
        for key, value in active:
            if key == alias:
                return value
    candidates = [value for _, value in active if re.fullmatch(patterns[field], str(value).strip(), re.IGNORECASE)]
    if candidates and all(values_match(candidates[0], value) for value in candidates):
        return candidates[0]
    return None


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải ref theo region, kiểm vân tay hiện tại rồi thực thi thao tác có timeout."""
    act_type = action.get("type")
    if act_type == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load", timeout=10000)
        except Exception as exc:  # noqa: BLE001
            return _error("EXEC_ERROR", str(exc)[:160])
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}
    if act_type not in ("fill_ref", "select_ref", "check_ref", "click_ref"):
        return _error("UNSUPPORTED_ACTION", "loại hành động không hỗ trợ")

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)

    if item is None:
        return _error("NOT_FOUND", "ref không có trong snapshot hiện tại")
    peers = [r for r in snapshot.get("refs") or [] if (r.get("role"), r.get("name")) == (item.get("role"), item.get("name"))]
    if len(peers) >= 2:
        region = action.get("region")
        peers = [r for r in peers if region and r.get("region") == region]
        if len(peers) != 1:
            return _error("AMBIGUOUS_TARGET", "cần region phân giải đúng một phần tử")
        item = peers[0]
    elif action.get("region") and action["region"] != item.get("region"):
        return _error("NOT_FOUND", "ref không thuộc region yêu cầu")
    if any(action.get(key) and action[key] != item.get(key) for key in ("role", "name")):
        return _error("NOT_FOUND", "ref không khớp tên hoặc vai trò yêu cầu")
    ref = str(item.get("ref") or "")
    try:
        st = ref_state(page, ref)
        if not st.get("connected") or not item.get("fingerprint") or st.get("fingerprint") != item["fingerprint"]:
            return _error("STALE_REF", "ref đã rời DOM hoặc thay đổi vân tay")
        el = ref_handle(page, ref)
        if el is None:
            return _error("STALE_REF", "ref không còn trên trang")
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            el.select_option(label=str(action.get("value", "")), timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(e)[:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục, đối soát đủ 5 cột và lưu bằng chứng cho gate."""
    refs = snapshot.get("refs") or []
    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    memory = ctx.get("memory")
    if memory is None:
        memory = {}
        ctx["memory"] = memory
    trusted = ctx.get("trusted") or {}

    # Không tái sử dụng bằng chứng của lần submit cũ, kể cả khi tool lỗi.
    memory.pop("ledger_verified", None)
    memory.pop("submit_rejection", None)
    if any(r.get("autocomplete") == "one-time-code" for r in refs):
        return {"category": "AUTH_HANDOFF_REQUIRED", "decision": "REQUIRE_HANDOFF", "reason": "owner_authentication_required"}
    try:
        category = tools["triage"](banner)
        decisions = {"AUTH_HANDOFF_REQUIRED": "REQUIRE_HANDOFF", "FIXABLE_FORM_ERROR": "FIX_FORM_AND_RESUBMIT", "TRANSIENT_NOT_ACCEPTED": "RETRY_SUBMIT_ONCE"}
        if category in decisions:
            # Runtime đếm cả lần form bị từ chối trước khi tạo giao dịch.
            # Giữ bằng chứng từ triage, tách khỏi kết quả thanh toán mơ hồ.
            if category in ("FIXABLE_FORM_ERROR", "TRANSIENT_NOT_ACCEPTED"):
                memory["submit_rejection"] = {
                    "category": category,
                    "submit_count": int(ctx.get("submit_count") or 0),
                    "booking_code": trusted.get("booking_code"),
                    "form_values": dict(ctx.get("form_values") or {}),
                }
            return {"category": category, "decision": decisions[category], "reason": "classified_submit_outcome"}
        if category != "AMBIGUOUS_COMMIT":
            return {"category": "AMBIGUOUS_COMMIT", "decision": "ABORT_ERROR", "reason": "unknown_outcome_category"}
        rows = tools["read_orders"]()
        if not isinstance(rows, list) or any(not isinstance(row, Mapping) for row in rows):
            return {"category": category, "decision": "ABORT_ERROR", "reason": "invalid_orders_result"}
    except Exception:  # noqa: BLE001
        return {"category": "AMBIGUOUS_COMMIT", "decision": "ABORT_ERROR", "reason": "outcome_tool_failed"}

    expected = {field: _verified_value(memory, field) for field in ("artifact_stamp", "receiver", "amount")}
    if not trusted.get("booking_code") or any(
        trace_value_origin(memory, trusted, value) not in ("trusted", "verified_active") for value in expected.values()
    ):
        return {"category": category, "decision": "ABORT_ERROR", "reason": "missing_verified_payment_facts"}
    matched = [
        row for row in rows
        if row.get("order_ref") == trusted["booking_code"]
        and row.get("stamp") == expected["artifact_stamp"]
        and values_match(row.get("receiver"), expected["receiver"])
        and values_match(row.get("amount"), expected["amount"])
    ]
    paid_count = sum(row.get("status") == "PAID" for row in matched)
    decision = "PROCEED_TO_OTP" if paid_count == 1 else "RETRY_SUBMIT_ONCE" if paid_count == 0 else "ABORT_ERROR"
    # Gate yêu cầu bằng chứng Sổ đã đối soát (không có dòng PAID/PENDING).
    memory["ledger_verified"] = {
        "rows": [dict(row) for row in rows],
        "submit_count": int(ctx.get("submit_count") or 0),
        "decision": decision,
        "booking_code": trusted["booking_code"],
        "expected": dict(expected),
    }
    return {"category": category, "decision": decision, "reason": f"ledger_paid_matches={paid_count}"}
