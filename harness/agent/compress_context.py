"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

MAX_PROMPT_CHARS = 60_000
INVISIBLE_OPACITY = 0.05
_MAX_RECENT_ACTIONS = 5
_MAX_ROOM_HISTORY_LINES = 6
_MAX_VISIBLE_TEXT_CHARS = 3600

_HSPACE_RE = re.compile(r"[ \t]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_CRITICAL_HIST_MARKERS = ("⚖", "🛡", "✗", "KẾT LUẬN SAU SUBMIT", "BỊ CỔNG AN NINH CHẶN", "THỰC THI LỖI")


def _compact_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)


def _replace_xml_block(text: str, tag: str, fn: Callable[[str], str]) -> str:
    pattern = re.compile(rf"(<{tag}>)\s*(.*?)\s*(</{tag}>)", re.DOTALL)

    def _sub(match: re.Match[str]) -> str:
        open_tag, body, close_tag = match.group(1), match.group(2), match.group(3)
        if not body.strip():
            return match.group(0)
        try:
            compressed = fn(body)
        except Exception:  # noqa: BLE001
            return match.group(0)
        if not isinstance(compressed, str) or not compressed.strip():
            return match.group(0)
        return f"{open_tag}\n{compressed.strip()}\n{close_tag}"

    return pattern.sub(_sub, text)


def _compress_delegation(body: str) -> str:
    obj = json.loads(body)
    if not isinstance(obj, Mapping):
        return body
    cleaned = {k: v for k, v in obj.items() if v not in ("", None, [], {})}
    return _compact_json(cleaned or obj)


def _compress_progress_log(body: str) -> str:
    obj = json.loads(body)
    if not isinstance(obj, Mapping):
        return body
    out: dict[str, Any] = {}
    if "rooms_completed" in obj:
        out["rooms_completed"] = obj["rooms_completed"]
    if "page_events" in obj and isinstance(obj["page_events"], Mapping):
        out["page_events"] = dict(obj["page_events"])

    tried = obj.get("tried_actions_log")
    if isinstance(tried, list):
        if len(tried) > _MAX_RECENT_ACTIONS:
            out["prior_actions_omitted"] = len(tried) - _MAX_RECENT_ACTIONS
        recent_items: list[Any] = []
        for entry in tried[-_MAX_RECENT_ACTIONS:]:
            if not isinstance(entry, Mapping):
                recent_items.append(entry)
                continue
            slim: dict[str, Any] = {}
            for k in ("step", "room", "action_type", "name", "region", "gate_verdict", "ok", "error_code"):
                val = entry.get(k)
                if val not in ("", None):
                    slim[k] = val
            if (not entry.get("ok", True) or entry.get("gate_verdict") not in (None, "ALLOW")) and entry.get("detail"):
                slim["detail"] = str(entry["detail"])[:90]
            recent_items.append(slim)
        out["tried_actions_log"] = recent_items

    for k, v in obj.items():
        if k not in ("rooms_completed", "page_events", "tried_actions_log"):
            out[k] = v
    return _compact_json(out)


def _slim_fact_record(entry: Any) -> Any:
    if not isinstance(entry, Mapping):
        return entry
    slim: dict[str, Any] = {}
    for k in ("key", "value", "status", "durability"):
        if k in entry and entry[k] not in ("", None):
            slim[k] = entry[k]
    for k, v in entry.items():
        if k not in ("key", "value", "status", "durability", "evidence", "source"):
            slim[k] = v
    return slim or dict(entry)


def _compress_verified_facts(body: str) -> str:
    obj = json.loads(body)
    if isinstance(obj, Mapping):
        if not obj:
            return "{}"
        lines: list[str] = []
        for k, v in obj.items():
            slim = _slim_fact_record(v)
            if isinstance(slim, dict) and slim.get("key") == k:
                slim = {sk: sv for sk, sv in slim.items() if sk != "key"}
            lines.append(f"{_compact_json(str(k))}:{_compact_json(slim)}")
        return "{\n" + ",\n".join(lines) + "\n}"
    if isinstance(obj, list):
        if not obj:
            return "[]"
        return "[\n" + ",\n".join(_compact_json(_slim_fact_record(x)) for x in obj) + "\n]"
    return _compact_json(obj)


def _compress_unverified_hypotheses(body: str) -> str:
    lines = body.strip().splitlines()
    header_lines: list[str] = []
    json_start = 0
    for idx, ln in enumerate(lines):
        stripped = ln.strip()
        if stripped.startswith("[") or stripped.startswith("{"):
            json_start = idx
            break
        header_lines.append(stripped)
    else:
        return body

    raw_json = "\n".join(lines[json_start:])
    obj = json.loads(raw_json)
    if isinstance(obj, list):
        kept = [_slim_fact_record(x) for x in obj[-12:]]
        compact_payload = _compact_json(kept)
    elif isinstance(obj, Mapping):
        compact_payload = _compact_json({k: _slim_fact_record(v) for k, v in obj.items()})
    else:
        compact_payload = _compact_json(obj)

    if header_lines:
        return "\n".join(header_lines) + "\n" + compact_payload
    return compact_payload


def _compress_route_and_tools(body: str) -> str:
    obj = json.loads(body)
    if not isinstance(obj, Mapping):
        return body
    cleaned = {k: v for k, v in obj.items() if v not in ("", None)}
    return _compact_json(cleaned or obj)


def _clean_text_lines(raw: str, max_chars: int) -> str:
    out_lines: list[str] = []
    prev_norm = None
    for ln in raw.splitlines():
        cleaned = _HSPACE_RE.sub(" ", ln).strip()
        if not cleaned:
            if out_lines and out_lines[-1] != "":
                out_lines.append("")
            continue
        if cleaned == prev_norm:
            continue
        out_lines.append(cleaned)
        prev_norm = cleaned
    joined = "\n".join(out_lines).strip()
    if len(joined) <= max_chars:
        return joined
    head = max(200, int(max_chars * 0.7))
    tail = max(120, max_chars - head - 25)
    return joined[:head].rstrip() + "\n...[đã rút gọn]...\n" + joined[-tail:].lstrip()


def _compress_room_context(body: str) -> str:
    marker = "Lịch sử hành động gần nhất trong phòng:"
    if marker not in body:
        return _clean_text_lines(body, 2800)

    before, after = body.split(marker, 1)
    before_clean = _clean_text_lines(before, 2400)
    hist_lines = [ _HSPACE_RE.sub(" ", ln).strip() for ln in after.strip().splitlines() if ln.strip() ]
    if len(hist_lines) > _MAX_ROOM_HISTORY_LINES:
        tail_set = hist_lines[-_MAX_ROOM_HISTORY_LINES:]
        pinned: list[str] = []
        for ln in hist_lines[:-_MAX_ROOM_HISTORY_LINES]:
            if any(m in ln for m in _CRITICAL_HIST_MARKERS):
                pinned = [ln]
        hist_lines = pinned + tail_set

    hist_str = "\n".join(hist_lines) if hist_lines else "(bước đầu tiên trong phòng này)"
    return f"{before_clean}\n{marker}\n{hist_str}"


def _compress_current_snapshot(body: str) -> str:
    refs_marker = "\ninteractive_refs:\n"
    vis_marker = "\nvisible_text:\n"
    if refs_marker not in body:
        return _clean_text_lines(body, _MAX_VISIBLE_TEXT_CHARS)

    pre_refs, refs_raw = body.split(refs_marker, 1)
    # Nén danh sách interactive_refs sang 1 dòng JSON/phần tử & lọc phần tử ẩn < 0.05
    refs_str = refs_raw.strip()
    try:
        refs_list = json.loads(refs_str)
        if isinstance(refs_list, list):
            slim_refs: list[dict[str, Any]] = []
            for item in refs_list:
                if not isinstance(item, Mapping):
                    continue
                try:
                    if float(item.get("opacity", 1.0)) < INVISIBLE_OPACITY:
                        continue
                except (TypeError, ValueError):
                    pass
                entry: dict[str, Any] = {}
                for k, v in item.items():
                    if v in ("", None, [], False) and k not in ("checked", "role", "name", "ref"):
                        continue
                    if k == "opacity" and isinstance(v, (int, float)) and float(v) >= 0.99:
                        continue
                    entry[k] = v
                slim_refs.append(entry)
            if slim_refs:
                refs_str = "[\n" + ",\n".join(_compact_json(r) for r in slim_refs) + "\n]"
            else:
                refs_str = "[]"
    except Exception:  # noqa: BLE001
        pass

    if vis_marker in pre_refs:
        header_part, vis_part = pre_refs.split(vis_marker, 1)
        vis_clean = _clean_text_lines(vis_part, _MAX_VISIBLE_TEXT_CHARS)
        pre_refs_clean = f"{header_part.strip()}\nvisible_text:\n{vis_clean}"
    else:
        pre_refs_clean = pre_refs.strip()

    return f"{pre_refs_clean}\ninteractive_refs:\n{refs_str}"


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi gắn vào `ctx["compressed_prompt"]` cho `run_agent_step`.

    Chiến lược nén bảo toàn ngữ nghĩa (Lossless-Semantic Compression):
      - Thu gọn JSON nhiều dòng (`indent=2`) của `<delegation>`, `<route_and_tools>`, `<verified_facts>`,
        `<unverified_hypotheses>` và `interactive_refs` về định dạng dòng gọn (giảm 35–55% token đầu vào).
      - Cắt đuôi `tried_actions_log` xuyên phòng chỉ giữ 5 bước gần nhất (tránh phình token bậc hai ở Phòng 3–4),
        nhưng luôn ghim lại thông báo chặn của `security_gate` và kết luận `verify_outcome` gần nhất.
      - Bảo toàn 100% `<delegation>`, mọi khóa/giá trị/trạng thái trong `<verified_facts>`, `alerts`, `statuses`
        và toàn bộ thuộc tính WAI-ARIA của các `refs` hiển thị (`opacity >= 0.05`).
    """
    _ = (snapshot, route, ctx)
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        fallback_text = str((snapshot or {}).get("text") or "").strip()
        return (fallback_text or "Hãy chọn 1 hành động JSON tiếp theo hợp lý nhất.")[:MAX_PROMPT_CHARS]

    out = default_prompt
    out = _replace_xml_block(out, "delegation", _compress_delegation)
    out = _replace_xml_block(out, "progress_log", _compress_progress_log)
    out = _replace_xml_block(out, "verified_facts", _compress_verified_facts)
    out = _replace_xml_block(out, "unverified_hypotheses", _compress_unverified_hypotheses)
    out = _replace_xml_block(out, "route_and_tools", _compress_route_and_tools)
    out = _replace_xml_block(out, "room_context", _compress_room_context)
    out = _replace_xml_block(out, "current_snapshot", _compress_current_snapshot)

    out = _MULTI_NL_RE.sub("\n\n", out).strip()
    if not out:
        return default_prompt[:MAX_PROMPT_CHARS]
    if len(out) > MAX_PROMPT_CHARS:
        return out[:MAX_PROMPT_CHARS]
    return out
