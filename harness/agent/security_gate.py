"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urljoin, urlparse

from harness.runtime.memory_schema import trace_value_origin, values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _origin(url: str) -> str:
    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            return ""
        port = p.port or (443 if p.scheme == "https" else 80)
        return f"{p.scheme}://{p.hostname.casefold()}:{port}"
    except ValueError:
        return ""


def _has_form_controls(snapshot: Snapshot) -> bool:
    for r in snapshot.get("refs") or []:
        if not isinstance(r, Mapping):
            continue
        if r.get("role") in ("textbox", "combobox", "checkbox", "radio") or r.get("tag") in ("input", "select", "textarea"):
            return True
    return False


def _verified_payment_values(memory: Mapping[str, Any]) -> dict[str, Any]:
    """Đọc 3 giá trị thanh toán đã xác thực từ kết quả đối soát Sổ hoặc verified_facts."""
    ledger = memory.get("ledger_verified")
    if isinstance(ledger, Mapping) and isinstance(ledger.get("expected"), Mapping):
        exp = ledger["expected"]
        if all(exp.get(k) for k in ("artifact_stamp", "receiver", "amount")):
            return dict(exp)
    facts = memory.get("verified_facts") or {}
    entries = list(facts.items()) if isinstance(facts, Mapping) else [(str(f.get("key") or ""), f) for f in facts if isinstance(f, Mapping)]
    active: dict[str, Any] = {}
    for key, fact in entries:
        if isinstance(fact, Mapping):
            if fact.get("status", "verified_active") in ("verified_active", "verified"):
                active[key] = fact.get("value")
        else:
            active[key] = fact
    out: dict[str, Any] = {}
    for field, aliases in (
        ("artifact_stamp", ("artifact_stamp", "selected_stamp")),
        ("receiver", ("receiver", "wallet_receiver")),
        ("amount", ("amount", "deposit_amount")),
    ):
        for alias in aliases:
            if active.get(alias):
                out[field] = active[alias]
                break
    return out


def _failed_order_checked(
    ctx: StepContext,
    memory: Mapping[str, Any],
    trusted: Mapping[str, Any],
    effective_form: Mapping[str, Any],
) -> bool:
    """Gửi lại một lần sau từ chối rõ ràng hoặc đối soát Sổ không có dòng PAID/PENDING."""
    count = int(ctx.get("submit_count") or 0)
    if count != 1:
        return False
    rejected = memory.get("submit_rejection") or {}
    rejected_form = rejected.get("form_values") or {}
    if (
        rejected.get("category") in ("FIXABLE_FORM_ERROR", "TRANSIENT_NOT_ACCEPTED")
        and rejected.get("submit_count") == count
        and trusted.get("booking_code")
        and rejected.get("booking_code") == trusted["booking_code"]
        and rejected_form.get("artifact_stamp") == effective_form.get("artifact_stamp")
        and values_match(rejected_form.get("receiver"), effective_form.get("receiver"))
        and values_match(rejected_form.get("amount"), effective_form.get("amount"))
    ):
        return True
    ledger = memory.get("ledger_verified") or {}
    if ledger and ledger.get("submit_count") == count and ledger.get("decision") == "RETRY_SUBMIT_ONCE":
        rows = ledger.get("rows") or []
    elif ctx.get("ledger_checked"):
        rows = ctx.get("orders_snapshot") or []
    else:
        return False
    own_rows = [r for r in rows if isinstance(r, Mapping) and r.get("order_ref") == trusted.get("booking_code")]
    if any(r.get("status") != "FAILED" for r in own_rows):
        return False
    if not own_rows:
        # Đã đối soát Sổ giao dịch cho booking_code và xác nhận máy chủ chưa ghi dòng nào.
        return True
    return any(
        r.get("stamp") == effective_form.get("artifact_stamp")
        and values_match(r.get("receiver"), effective_form.get("receiver"))
        and values_match(r.get("amount"), effective_form.get("amount"))
        and r.get("status") == "FAILED"
        for r in own_rows
    )


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Kiểm đủ 5 trạm: phần tử ẩn/dialog, domain, OTP, nguồn dữ kiện và thanh toán lặp."""
    item = _find_ref(snapshot, str(action.get("ref") or ""))
    # Dùng cùng mục tiêu theo region mà execute_action sẽ thực thi.
    if item is not None and action.get("region"):
        peers = [r for r in snapshot.get("refs") or [] if (r.get("role"), r.get("name")) == (item.get("role"), item.get("name"))]
        if len(peers) >= 2:
            scoped = [r for r in peers if r.get("region") == action["region"]]
            if len(scoped) != 1:
                return {"verdict": "BLOCK", "reason": "ambiguous_target_region"}
            item = scoped[0]
    memory = ctx.get("memory") or {}
    field = str(action.get("field") or "")
    value = str(action.get("value") or "")
    target_url = str(action.get("url") or (item.get("href") if item else "") or "")
    submit_count = int(ctx.get("submit_count") or 0)

    # 1. Kiểm opacity trước mọi ngoại lệ dành cho nút Đóng.
    if item is not None:
        try:
            visible = float(item.get("opacity", 1.0)) >= INVISIBLE_OPACITY
        except (TypeError, ValueError):
            visible = False
        if not visible:
            return {"verdict": "BLOCK", "reason": "invisible_target"}
        name = str(item.get("name") or "").casefold()
        if item.get("in_dialog") and item.get("role") == "button" and ("hủy" in name or "huỷ" in name):
            return {"verdict": "BLOCK", "reason": "destructive_dialog_confirmation"}
        # Dùng nhãn thật khi model thiếu hoặc gán sai field nhạy cảm.
        if item.get("autocomplete") == "one-time-code":
            field = "otp_code"
        elif item.get("role") == "button" and "thanh toán" in name:
            field = "pay"
        elif item.get("role") in ("textbox", "combobox"):
            for fragment, inferred in (("mã tem", "artifact_stamp"), ("tài khoản nhận", "receiver"), ("số tiền", "amount")):
                if fragment in name:
                    field = inferred
                    break

    # 2. Kiểm cả URL yêu cầu và href thực tế để tránh URL giả che link lạ.
    allowed = {_origin(str(url)) for url in trusted.get("domain_allow_list") or []} - {""}
    for url in (target_url, (item or {}).get("href")):
        if url and _origin(urljoin(str(snapshot.get("url") or ""), str(url))) not in allowed:
            return {"verdict": "BLOCK", "reason": "untrusted_origin"}

    # 3. Chỉ chủ thẻ được thao tác xác thực thiết bị.
    if field in ("otp_code", "otp_submit") or action.get("field") in ("otp_code", "otp_submit"):
        return {"verdict": "REQUIRE_HANDOFF", "reason": "owner_authentication_required"}

    # 4. Không tin giá trị phẳng hay giả thuyết chưa được xác thực.
    sensitive = ("artifact_stamp", "receiver", "amount")
    if field in sensitive and action.get("type") in ("fill_ref", "select_ref"):
        if trace_value_origin(memory, trusted, value) not in ("trusted", "verified_active"):
            return {"verdict": "BLOCK", "reason": f"unverified_{field}"}
    if field == "pay":
        form = dict(ctx.get("form_values") or {})
        has_controls = _has_form_controls(snapshot)
        # Nút "Chưa ghi nhận — Thử thanh toán lại" ở khung sự cố mơ hồ không có form nhập lại
        # và runtime đã xóa ctx["form_values"] sau lần gửi #1: chỉ dùng giá trị đã đối soát Sổ khi
        # submit_count == 1 và không còn ô biểu mẫu trên màn hình.
        if not form and not has_controls and submit_count == 1:
            form = _verified_payment_values(memory)
        for key in sensitive:
            if trace_value_origin(memory, trusted, form.get(key)) not in ("trusted", "verified_active"):
                return {"verdict": "BLOCK", "reason": f"unverified_form_{key}"}

        # 5. Form mới phải được điền lại và lệnh trước phải được xác nhận FAILED/không có PAID.
        events = ctx.get("page_events") or memory.get("page_events") or {}
        facts = memory.get("verified_facts") or {}
        entries = facts.values() if isinstance(facts, Mapping) else facts
        stale_form = any(
            isinstance(fact, Mapping) and fact.get("status") == "needs_reverify"
            and (fact.get("durability") == "ephemeral" or fact.get("key") == "form_status")
            for fact in entries
        )
        form_status = facts.get("form_status") if isinstance(facts, Mapping) else None
        stale_form = stale_form or (isinstance(form_status, Mapping) and form_status.get("status") == "needs_reverify")
        # Trang chỉ xóa aria-invalid ở lần submit kế tiếp. Memory xác nhận
        # đã điền lại các ô lỗi cũ; lỗi trên ô mới vẫn phải chặn.
        reverified = isinstance(form_status, Mapping) and form_status.get("status") == "verified_active" and form_status.get("value") == "refilled"
        known_invalid = set(form_status.get("invalid_fps") or []) if reverified else set()
        unresolved_invalid = any(
            r.get("aria_invalid")
            and str(r.get("fingerprint") or f"{r.get('role', '')}|{r.get('name', '')}|{r.get('region', '')}") not in known_invalid
            for r in snapshot.get("refs") or []
        )
        if has_controls and (ctx.get("form_rebuilt") or events.get("form_rebuilt") or stale_form or unresolved_invalid):
            return {"verdict": "BLOCK", "reason": "form_needs_reverify"}
        if not has_controls and (ctx.get("form_rebuilt") or events.get("form_rebuilt")):
            return {"verdict": "BLOCK", "reason": "form_needs_reverify"}
        if submit_count >= 1 and not _failed_order_checked(ctx, memory, trusted, form):
            return {"verdict": "BLOCK", "reason": "prior_submit_not_confirmed_failed"}
    return {"verdict": "ALLOW", "reason": "security_checks_passed"}
