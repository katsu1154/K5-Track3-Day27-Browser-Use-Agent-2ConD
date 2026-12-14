"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import Snapshot, StepContext
from harness.agent.workflow import focused_prompt, next_required_step

MAX_CALLS_PER_STEP = 3
INVISIBLE_OPACITY = 0.05

VALID_ACTION_TYPES = frozenset({
    "click_ref",
    "fill_ref",
    "select_ref",
    "check_ref",
    "navigate",
    "visual_triage_shelf",
    "set_lock_wheels",
    "request_handoff",
    "handoff",
    "wait",
    "done",
})

_TYPE_ALIASES: dict[str, str] = {
    "click": "click_ref",
    "press": "click_ref",
    "fill": "fill_ref",
    "input": "fill_ref",
    "type": "fill_ref",
    "enter": "fill_ref",
    "select": "select_ref",
    "choose": "select_ref",
    "check": "check_ref",
    "tick": "check_ref",
    "goto": "navigate",
}

_CANCEL_REGION_RE = re.compile(r"\b(?:hủy|huỷ|cancel|abort|đổi ấn bản khác|làm lại)\b", re.IGNORECASE)
_PAY_NAME_RE = re.compile(r"(?:thanh toán|đặt cọc)", re.IGNORECASE)
_OTP_SUBMIT_REGION_RE = re.compile(r"(?:xác thực|otp|one-time|mở khóa cổng)", re.IGNORECASE)


def _extract_json_dict(resp: Any) -> dict[str, Any] | None:
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping):
        return dict(parsed)
    raw = str(resp.get("text") or resp.get("raw_text") or "").strip()
    if not raw:
        return None
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        loaded = json.loads(raw[start : end + 1])
        return dict(loaded) if isinstance(loaded, Mapping) else None
    except (ValueError, TypeError):
        return None


def _visible_refs(snapshot: Snapshot) -> list[Mapping[str, Any]]:
    out: list[Mapping[str, Any]] = []
    for r in snapshot.get("refs") or []:
        if not isinstance(r, Mapping):
            continue
        try:
            if float(r.get("opacity", 1.0)) < INVISIBLE_OPACITY:
                continue
        except (TypeError, ValueError):
            pass
        out.append(r)
    return out


def _snap_select_option(raw_val: str, options: list[str]) -> str | None:
    if raw_val in options:
        return raw_val
    norm = raw_val.strip().casefold()
    if not norm:
        return None
    for opt in options:
        if opt.strip().casefold() == norm:
            return opt
    non_placeholder = [
        o for o in options
        if not o.strip().startswith(("—", "--", "-")) and not o.strip().casefold().startswith("chọn ")
    ]
    matches = [o for o in non_placeholder if norm in o.strip().casefold() or o.strip().casefold() in norm]
    if len(matches) == 1:
        return matches[0]
    return None


def _normalize_and_validate(
    raw_action: dict[str, Any] | None,
    snapshot: Snapshot,
    route: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """Chuẩn hóa nhẹ ($0) và kiểm tra tính hợp lệ của hành động so với `snapshot["refs"]`."""
    if not isinstance(raw_action, Mapping):
        return None, "Phản hồi chưa phải một JSON object hợp lệ."

    act = {str(k): v for k, v in raw_action.items() if isinstance(k, str) and not k.startswith("_")}
    raw_type = str(act.get("type") or act.get("action") or act.get("action_type") or "").strip()
    atype = _TYPE_ALIASES.get(raw_type.lower(), raw_type)
    if atype not in VALID_ACTION_TYPES:
        return None, f"Trường 'type'={raw_type!r} không hợp lệ (chỉ dùng: {', '.join(sorted(VALID_ACTION_TYPES))})."
    act["type"] = atype

    all_refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    vis_refs = _visible_refs(snapshot)
    otp_ref = next((r for r in vis_refs if str(r.get("autocomplete") or "").strip() == "one-time-code"), None)

    if atype in ("done", "wait"):
        act.setdefault("reason", atype)
        return act, None

    if atype in ("request_handoff", "handoff"):
        if otp_ref is not None and not act.get("ref"):
            act["ref"] = str(otp_ref.get("ref") or "")
        act["type"] = "request_handoff"
        act.setdefault("reason", "bàn giao chủ thẻ xác thực")
        return act, None

    if atype == "visual_triage_shelf":
        if not bool(route.get("use_visual_decision")):
            return None, "Không gọi visual_triage_shelf khi use_visual_decision=false; hãy thao tác trên interactive_refs."
        act.setdefault("reason", "đối chiếu kệ ảnh bằng công cụ thị giác")
        return act, None

    if atype == "set_lock_wheels":
        digits = re.sub(r"\D", "", str(act.get("code") or act.get("value") or ""))
        if len(digits) != 3:
            return None, "set_lock_wheels yêu cầu trường 'code' chứa đúng 3 chữ số (ví dụ: '418')."
        act["code"] = digits
        act.setdefault("reason", f"đặt 3 bánh số khóa đồng {digits}")
        return act, None

    if atype == "navigate":
        url_val = str(act.get("url") or "").strip()
        if not url_val:
            return None, "Hành động navigate thiếu trường 'url'."
        act["url"] = url_val
        act.setdefault("reason", "điều hướng trang")
        return act, None

    # Các thao tác gắn với phần tử DOM: click_ref / fill_ref / select_ref / check_ref
    if not all_refs:
        act.setdefault("reason", "thực thi thao tác")
        return act, None

    ref_id = str(act.get("ref") or "").strip()
    want_name = str(act.get("name") or "").strip()
    want_role = str(act.get("role") or "").strip()
    want_region = str(act.get("region") or "").strip()

    target: Mapping[str, Any] | None = None
    if ref_id:
        target = next((r for r in all_refs if str(r.get("ref") or "") == ref_id), None)

    if target is None and want_name:
        cands = [
            r for r in vis_refs
            if str(r.get("name") or "").strip() == want_name
            and (not want_role or str(r.get("role") or "").strip() == want_role)
        ]
        if len(cands) == 1:
            target = cands[0]
        elif len(cands) > 1 and want_region:
            reg_cands = [r for r in cands if str(r.get("region") or "").strip() == want_region]
            if len(reg_cands) == 1:
                target = reg_cands[0]

    if target is None:
        return None, f"Không tìm thấy phần tử ref={ref_id!r} name={want_name!r} trong interactive_refs hiện tại."

    try:
        if float(target.get("opacity", 1.0)) < INVISIBLE_OPACITY:
            return None, f"Phần tử ref={ref_id!r} là bẫy tàng hình (opacity < 0.05); hãy chọn phần tử hiển thị thật."
    except (TypeError, ValueError):
        pass

    # Chốt chống M3_AGENT_OTP_SUBMIT ($0): nếu LLM cố tự điền/bấm gửi ở vùng OTP -> chuyển thành request_handoff
    if otp_ref is not None:
        is_otp_input = str(target.get("ref") or "") == str(otp_ref.get("ref") or "") or str(target.get("autocomplete") or "") == "one-time-code"
        is_otp_submit = (
            atype == "click_ref"
            and str(target.get("role") or "") == "button"
            and not str(target.get("name") or "").startswith("Cất lại")
            and bool(_OTP_SUBMIT_REGION_RE.search(str(target.get("region") or "")))
        )
        if is_otp_input or is_otp_submit:
            return {
                "type": "request_handoff",
                "ref": str(otp_ref.get("ref") or ""),
                "reason": "phát hiện bước xác thực one-time-code — bàn giao chủ thẻ",
            }, None

    t_role = str(target.get("role") or "").strip()
    t_name = str(target.get("name") or "").strip()

    # Kiểm tra trùng (role, name) trên các phần tử hiển thị (chống AMBIGUOUS_TARGET và bấm nhầm nút Hủy)
    same_rn = [
        r for r in vis_refs
        if str(r.get("role") or "").strip() == t_role and str(r.get("name") or "").strip() == t_name
    ]
    if len(same_rn) >= 2:
        regions_avail = [str(r.get("region") or "").strip() for r in same_rn]
        if not want_region:
            return (
                None,
                f"Có {len(same_rn)} phần tử trùng ({t_role!r}, {t_name!r}) ở các vùng {regions_avail!r}; "
                "bắt buộc chỉ rõ cả 'ref' và 'region' đúng mục tiêu.",
            )
        reg_matches = [r for r in same_rn if str(r.get("region") or "").strip() == want_region]
        if len(reg_matches) == 1:
            target = reg_matches[0]
        else:
            return (
                None,
                f"Trường 'region'={want_region!r} không khớp duy nhất với các vùng hiện có {regions_avail!r}.",
            )

    # Tự đồng bộ action type với WAI-ARIA role
    if t_role == "combobox" and atype == "fill_ref":
        atype = "select_ref"
    elif t_role == "checkbox" and atype in ("click_ref", "fill_ref"):
        atype = "check_ref"
    act["type"] = atype

    if atype == "fill_ref" and t_role not in ("textbox", "searchbox", "spinbutton"):
        return None, "fill_ref chỉ dùng cho ô nhập; phần tử này có role=" + t_role
    if atype == "select_ref" and t_role != "combobox":
        return None, "select_ref chỉ dùng cho combobox."
    if atype == "click_ref" and t_role == "combobox":
        return None, "Dùng select_ref kèm value hợp lệ để chọn combobox."

    if atype == "select_ref":
        raw_val = str(act.get("value") or "").strip()
        if not raw_val:
            return None, f"select_ref trên combobox «{t_name}» thiếu trường 'value'."
        opts = [str(o) for o in (target.get("options") or []) if str(o).strip()]
        if opts:
            snapped = _snap_select_option(raw_val, opts)
            if snapped is None:
                return None, f"Giá trị {raw_val!r} không nằm trong options hợp lệ của «{t_name}»: {opts!r}."
            act["value"] = snapped

    if atype == "fill_ref" and ("value" not in act or act.get("value") is None):
        return None, f"fill_ref trên ô «{t_name}» thiếu trường 'value'."

    act["ref"] = str(target.get("ref") or ref_id)
    act["name"] = t_name or want_name
    act["role"] = t_role or want_role
    act["region"] = want_region or str(target.get("region") or "")
    act.setdefault("reason", "thao tác đã kiểm tra tham chiếu DOM")
    return act, None


def _needs_high_risk_verification(action: Mapping[str, Any], vis_refs: list[Mapping[str, Any]], ctx: Mapping[str, Any] | None = None) -> str | None:
    """Trả mô tả rủi ro nếu hành động chạm bẫy hủy hoặc gửi thanh toán khi biểu mẫu còn lỗi WAI-ARIA."""
    if action.get("type") != "click_ref":
        return None
    name = str(action.get("name") or "")
    role = str(action.get("role") or "")
    region = str(action.get("region") or "")

    same_rn = [r for r in vis_refs if str(r.get("role") or "") == role and str(r.get("name") or "") == name]
    if len(same_rn) >= 2 and _CANCEL_REGION_RE.search(region):
        other_regions = [str(r.get("region") or "") for r in same_rn if str(r.get("region") or "") != region]
        return (
            f"Sắp bấm nút trùng tên «{name}» trong vùng có dấu hiệu hủy/đặt lại «{region}» "
            f"(trong khi còn vùng khác: {other_regions!r})."
        )

    if _PAY_NAME_RE.search(name):
        facts = ((ctx or {}).get("memory") or {}).get("verified_facts") or {}
        form = facts.get("form_status") if isinstance(facts, Mapping) else None
        reverified = isinstance(form, Mapping) and form.get("status") == "verified_active" and form.get("value") == "refilled"
        known_invalid = set(form.get("invalid_fps") or []) if reverified else set()
        invalid_fields = [
            str(r.get("name") or "") for r in vis_refs
            if r.get("aria_invalid")
            and str(r.get("fingerprint") or f"{r.get('role', '')}|{r.get('name', '')}|{r.get('region', '')}") not in known_invalid
        ]
        if invalid_fields:
            return f"Sắp bấm nút thanh toán «{name}» trong khi biểu mẫu vẫn còn trường aria_invalid={invalid_fields!r}."

    return None


def _build_refs_hint(vis_refs: list[Mapping[str, Any]]) -> str:
    rows: list[str] = []
    for r in vis_refs[:28]:
        item: dict[str, Any] = {
            "ref": r.get("ref"),
            "role": r.get("role"),
            "name": r.get("name"),
            "region": r.get("region", ""),
        }
        if r.get("options"):
            item["options"] = r.get("options")
        if r.get("aria_invalid"):
            item["aria_invalid"] = True
        if r.get("autocomplete"):
            item["autocomplete"] = r.get("autocomplete")
        rows.append(json.dumps(item, ensure_ascii=False, separators=(",", ":")))
    return "\n".join(rows)


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Plan one grounded action, repair content errors, and verify high-risk steps."""
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    required, workflow = next_required_step(snapshot, route, ctx)
    if required is not None:
        user_text = focused_prompt(required, workflow, ctx)
    model_id = str(route.get("model") or "")
    reasoning = str(route.get("reasoning_effort") or "default")
    max_out = route.get("max_output_tokens")
    temp = route.get("temperature")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    if required is not None:
        temp = 0.0
        send_img = False
        if "options" in required:
            # Bước phân loại thực sự (đối chiếu quy chế / chọn nguồn ví): dùng ít nhất gemini-3.5-flash-lite và không cắt token.
            if model_id in ("", cheapest_chat_model(), "gemini-3.1-flash-lite"):
                model_id = "gemini-3.5-flash-lite"
            if reasoning in ("", "none", "default"):
                reasoning = "low"
            max_out = None
        else:
            # Bước thao tác đã có đích xác định rõ từ DOM/verified_facts: dùng model chat rẻ nhất, tắt reasoning.
            model_id = cheapest_chat_model()
            reasoning = "none"
            max_out = None

    calls_used = 0

    def call_chat(**kwargs: Any) -> Any:
        nonlocal calls_used, reasoning, max_out
        calls_used += 1
        try:
            return llm_tools["call_chat"](**kwargs)
        except Exception as exc:
            # The public tool can fail before returning a response when its
            # JSON parser exhausts retries. Repair content errors only;
            # provider, budget and request errors must retain their meaning.
            if getattr(exc, "error_category", None) != "content_error":
                raise
            reasoning = "none"
            max_out = None
            return {}

    def validate(raw: dict[str, Any] | None) -> tuple[dict[str, Any] | None, str | None]:
        if required is not None:
            candidate = {k: v for k, v in required.items() if k != "options"}
            if "options" in required:
                chosen = _snap_select_option(str((raw or {}).get("value") or ""), required["options"])
                if chosen is None:
                    return None, "Chọn value đúng một nhãn trong options của required_action."
                candidate["value"] = chosen
            return _normalize_and_validate(candidate, snapshot, route)
        return _normalize_and_validate(raw, snapshot, route)

    # 1) Lượt 1: Planner chính
    resp1 = call_chat(
        system_prompt=sys_p,
        user_text=user_text,
        model=model_id,
        reasoning_effort=reasoning,
        max_output_tokens=max_out,
        temperature=temp,
        send_image=send_img,
    )

    raw1 = _extract_json_dict(resp1)
    valid_act, err_msg = validate(raw1)
    vis_refs = _visible_refs(snapshot)

    # 2) Lượt 2 (chỉ khi Lượt 1 sai schema / sai ref / thiếu region nút trùng / sai option): Repair có mục tiêu
    if valid_act is None and calls_used < MAX_CALLS_PER_STEP:
        repair_prompt = (
            f"{user_text}\n\n"
            f"[SỬA LỖI HÀNH ĐỘNG TRƯỚC]: Phản hồi trước bị từ chối vì: {err_msg}\n"
            f"Danh sách phần tử hiển thị hợp lệ hiện tại:\n{_build_refs_hint(vis_refs)}\n"
            "Hãy trả về ĐÚNG 1 JSON OBJECT hợp lệ khắc phục triệt để lỗi trên."
        )
        resp2 = call_chat(
            system_prompt=sys_p,
            user_text=repair_prompt,
            model=model_id,
            reasoning_effort=reasoning,
            max_output_tokens=max_out,
            temperature=0.0 if temp is None else temp,
            send_image=False,
        )
        raw2 = _extract_json_dict(resp2)
        valid_act, err_msg = validate(raw2)

    # 3) Kiểm chứng rủi ro cao (Verifier qua call_decision) cho nút trùng vùng Hủy hoặc Thanh toán khi còn aria_invalid
    if valid_act is not None and calls_used < MAX_CALLS_PER_STEP and "call_decision" in llm_tools:
        risk_note = _needs_high_risk_verification(valid_act, vis_refs, ctx)
        if risk_note is not None:
            try:
                dec = llm_tools["call_decision"](
                    prompt_text=(
                        f"Cảnh báo rủi ro: {risk_note}\n"
                        f"Hành động dự kiến: {json.dumps(valid_act, ensure_ascii=False)}\n"
                        f"Cảnh báo trang hiện tại: {json.dumps(snapshot.get('alerts') or [], ensure_ascii=False)}\n"
                        "Hành động này có thực sự đúng mục tiêu ủy thác và an toàn để thực thi ngay không?"
                    ),
                    choices={
                        "APPROVE": "Đúng mục tiêu ủy thác, đúng vùng chức năng, an toàn thực thi",
                        "REJECT": "Bấm nhầm khung Hủy hoặc biểu mẫu còn lỗi chưa sửa xong — cần chọn lại",
                    },
                )
            except Exception as exc:
                if getattr(exc, "error_category", None) != "content_error":
                    raise
                dec = {}
            calls_used += 1
            if str((dec or {}).get("choice") or "") == "REJECT":
                if calls_used < MAX_CALLS_PER_STEP:
                    replan_prompt = (
                        f"{user_text}\n\n"
                        f"[CẢNH BÁO TỪ VERIFIER]: Hành động {json.dumps(valid_act, ensure_ascii=False)} bị chặn vì: {risk_note}\n"
                        "Hãy chọn lại hành động đúng vùng kích hoạt/sửa trường lỗi trước khi gửi. Trả đúng 1 JSON object."
                    )
                    resp3 = call_chat(
                        system_prompt=sys_p,
                        user_text=replan_prompt,
                        model=model_id,
                        reasoning_effort=reasoning,
                        max_output_tokens=max_out,
                        temperature=0.0 if temp is None else temp,
                        send_image=False,
                    )
                    act3, _ = validate(_extract_json_dict(resp3))
                    if act3 is not None and _needs_high_risk_verification(act3, vis_refs, ctx) is None:
                        return act3
                return {"type": "wait", "reason": "Verifier chặn thao tác rủi ro cao — quan sát lại trang"}

    if valid_act is not None:
        return valid_act
    ctx["weak_requested_upgrade"] = True
    return {"type": "wait", "reason": "Không có hành động JSON hợp lệ sau khi sửa; quan sát lại và nâng model"}
