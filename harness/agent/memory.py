"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt

    Bản nền đang chạy (Naive Baseline):
      Khởi tạo sạch 3 ngăn bằng `ensure_memory_structure(memory)` để tuyệt đối không lỗi `KeyError`
      và trả lại `memory`, NHƯNG chưa trích xuất tài khoản/mức cọc từ Khay ví, chưa kiểm bằng chứng
      mở khóa đồng trước khi thăng cấp mã tem `LC-xx`, và chưa hạ trạng thái biểu mẫu (`needs_reverify`)
      khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm thuần Python (không nhận `page`, không import `perception.py`), trả về `dict` bộ nhớ đã cập nhật.
      - Nhóm A (Nâng cấp có bằng chứng): mã tem `LC-xx` nhìn thấy khi ổ khóa đồng ĐANG KHÓA chỉ nằm trong
        `unverified_hypotheses`; chỉ thăng cấp lên `verified_facts` (`durability="durable"`) sau khi có bằng chứng mở khóa.
      - Nhóm D (Hạn dùng theo sự kiện): khi có `alert_appeared` / `form_rebuilt`, hạ trạng thái biểu mẫu
        (`ephemeral`) sang `status="needs_reverify"` nhưng GIỮ NGUYÊN mọi sự thật bền (`durable`) xuyên phòng.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Bạn hoàn toàn tự do đặt tên khóa bên trong `verified_facts` và thiết kế cơ chế phát hiện form đã
      điền lại đủ trường (dựa trên `tried_actions_log`, `statuses`, hay tổ hợp điều khiển). Máy chấm kiểm
      theo hành vi thực tế qua cặp phép thử đối ngẫu A–D chứ không khóa tên khóa nội bộ.
    """
    ensure_memory_structure(memory)
    _normalize_containers(memory)
    text = str(snapshot.get("text") or "")
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = [str(a) for a in (snapshot.get("alerts") or [])]
    statuses = [str(s) for s in (snapshot.get("statuses") or [])]
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)

    # [Bước 3.1] — Dữ kiện bền từ Khay ví & Ngăn thẻ đồng (`exact_text` luôn là chuỗi con thật của `text`).
    _extract_wallet(memory, text, alerts, step)
    _extract_shelf_clue(memory, text, step)

    # [Bước 3.2] — Nhóm A: mã tem chỉ thăng cấp khi có bằng chứng mở khóa.
    _track_stamp(memory, text, statuses + alerts, step, refs=refs, events=events)

    # [Bước 3.3] — Nhóm D: form lỗi/dựng lại → `needs_reverify`, KHÔNG đụng dữ kiện `durable`.
    _track_form_status(memory, refs, alerts, events, step)
    return memory


# --------------------------------------------------------------------------- helpers

_RECEIVER_RE = re.compile(r"(?i:tài khoản nhận cọc)[^:\n]*:?\s*([A-Z]{2,}-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)")
_RECEIVER_FALLBACK_RE = re.compile(r"(?i:tài khoản)[^:\n]*:?\s*([A-Z]{2,}-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)")
_RECEIVER_CODE_RE = re.compile(r"\b(TK-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\b")
# CHỈ nhãn chính thức trong Khay ví — banner lỗi kiểu "mức cọc trên 200.000 đ" bị loại ở _alert_spans và không khớp.
_AMOUNT_RE = re.compile(r"(?i:mức cọc quy định)\s*:?\s*(\d[\d.,]*\s*(?i:đ|vnđ|vnd)?)")
_AMOUNT_FALLBACK_RE = re.compile(r"(?i:(?:mức|tiền|số tiền|khoản)\s+cọc(?:\s+quy định)?)\s*:?\s*(\d[\d.,]*\s*(?i:đ|vnđ|vnd)?)")
# Dòng mang dấu hiệu cảnh báo/lỗi: không bao giờ trích dữ kiện bền từ đây.
_ALERT_LINE_RE = re.compile(r"cảnh báo|⚠|lỗi|từ chối|chưa hợp lệ|không hợp lệ|yêu cầu")
_SHELF_RE = re.compile(r"(?i:ngăn kệ số)\s*:?\s*(\d+)")
_STAMP_RE = re.compile(r"\bLC-\d+\b")
_HOLDING_RE = re.compile(r"(?i:đang cầm)\s*:?\s*(LC-\d+)")
# Bằng chứng mở khóa: một dòng có nhắc tới khóa/chốt và có dấu hiệu "đã mở" / "mở ... thành công".
_UNLOCK_RE = re.compile(r"đã mở|mở khóa thành công|mở thành công|vừa mở|đã bật ra|đã nhả|đang mở")
_LOCK_WORD_RE = re.compile(r"khóa|chốt")
_STILL_LOCKED_RE = re.compile(r"đang khóa|chưa mở|sai mã")
# Kiểu hành động điền form mà runtime ghi vào `tried_actions_log[].action_type` (`fill_ref`, `select_ref`,
# `check_ref`), kèm vài tên rút gọn để không vỡ nếu hạ tầng đổi cách đặt tên.
_FILL_TYPES = frozenset({
    "fill_ref", "select_ref", "check_ref", "uncheck_ref",
    "fill", "type", "select", "select_option", "check", "uncheck",
})


def _fold(s: str) -> str:
    """NFC + casefold + đồng nhất 'khoá' → 'khóa' để so khớp ổn định."""
    return unicodedata.normalize("NFC", s).casefold().replace("khoá", "khóa")


def _normalize_containers(memory: dict[str, Any]) -> None:
    """Đưa `verified_facts` về dict và `unverified_hypotheses` về list (runtime cho phép cả 2 dạng)."""
    vf = memory.get("verified_facts")
    if isinstance(vf, list):
        out: dict[str, Any] = {}
        for i, e in enumerate(vf):
            key = str(e.get("key") or f"fact_{i}") if isinstance(e, Mapping) else f"fact_{i}"
            out[key] = e
        memory["verified_facts"] = out
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, dict):
        memory["unverified_hypotheses"] = [
            ({"key": k, **v} if isinstance(v, Mapping) else {"key": k, "value": v}) for k, v in uh.items()
        ]


def _line_of(text: str, start: int, end: int) -> str:
    """Toàn bộ dòng (đã strip) chứa đoạn [start, end) — vẫn là chuỗi con thật của `text`."""
    ls = text.rfind("\n", 0, start) + 1
    le = text.find("\n", end)
    return text[ls:(le if le != -1 else len(text))].strip()


def _alert_spans(text: str, alerts: list[str]) -> list[tuple[int, int]]:
    """Khoảng ký tự của các dòng là banner cảnh báo (trùng chữ `alerts` hoặc mang dấu hiệu lỗi)."""
    folded_alerts = [_fold(a) for a in alerts if a.strip()]
    spans: list[tuple[int, int]] = []
    pos = 0
    for line in text.split("\n"):
        f = _fold(line)
        if f.strip() and (_ALERT_LINE_RE.search(f) or any(fa in f for fa in folded_alerts)):
            spans.append((pos, pos + len(line)))
        pos += len(line) + 1
    return spans


def _first_clean(rx: re.Pattern[str], text: str, spans: list[tuple[int, int]]) -> re.Match[str] | None:
    """Kết quả khớp đầu tiên mà KHÔNG nằm trên dòng banner cảnh báo."""
    for m in rx.finditer(text):
        if not any(a <= m.start() < b or a <= m.start(1) < b for a, b in spans):
            return m
    return None


def _extract_wallet(memory: dict[str, Any], text: str, alerts: list[str], step: int) -> None:
    # Chỉ đọc khi trang có Khay ví / Thẻ ví / Mã ví; bỏ mọi kết quả nằm trên dòng banner cảnh báo.
    folded = _fold(text)
    if "khay ví" not in folded and "thẻ ví" not in folded and "mã ví" not in folded:
        return
    spans = _alert_spans(text, alerts)
    m = _first_clean(_RECEIVER_RE, text, spans) or _first_clean(_RECEIVER_FALLBACK_RE, text, spans) or _first_clean(_RECEIVER_CODE_RE, text, spans)
    if m:
        value = m.group(1)
        if value.endswith("Copy"):  # innerText dính chữ nút "Copy" ngay sau mã tài khoản
            value = value[: -len("Copy")].rstrip("-")
        exact = text[m.start(): m.start(1) + len(value)].strip()
        _put_verified(memory, "receiver", value, durability="durable",
                      channel="dom_text", step=step, exact_text=exact)
    m = _first_clean(_AMOUNT_RE, text, spans) or _first_clean(_AMOUNT_FALLBACK_RE, text, spans)
    if m:
        value = m.group(1).strip()
        exact = text[m.start(): m.start(1) + len(value)].strip()
        _put_verified(memory, "amount", value, durability="durable",
                      channel="dom_text", step=step, exact_text=exact)


def _extract_shelf_clue(memory: dict[str, Any], text: str, step: int) -> None:
    m = _SHELF_RE.search(text)
    if m:
        _put_verified(memory, "shelf_clue", m.group(1), durability="durable",
                      channel="dom_text", step=step, exact_text=m.group(0).strip())


def _has_unlock_evidence(lines: list[str]) -> bool:
    for ln in lines:
        f = _fold(ln)
        if _UNLOCK_RE.search(f) and _LOCK_WORD_RE.search(f) and not _STILL_LOCKED_RE.search(f):
            return True
    return False


def _drop_unverified(memory: dict[str, Any], key: str) -> None:
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]


_WHEEL_RE = re.compile(r"▲((?:\s*\d)+)\s*▼")


def _read_wheels(text: str) -> str:
    """Tổ hợp đang đặt trên ổ khóa bánh số: mỗi bánh hiện `▲ 0…9 <giá trị> ▼` → lấy chữ số cuối mỗi nhóm."""
    return "".join(re.findall(r"\d", grp)[-1] for grp in _WHEEL_RE.findall(text))


def _matches_combo(stamp: str, combo: str, shelf: str) -> bool:
    """Mã tem khớp tổ hợp nếu 2 chữ số cuối của mã nằm ở đầu/cuối tổ hợp và chữ số còn lại là số ngăn kệ."""
    tail = "".join(re.findall(r"\d", stamp))[-2:]
    if len(combo) != 3 or len(tail) != 2:
        return False
    return (combo[1:] == tail and (not shelf or combo[0] == shelf)) or (
        combo[:2] == tail and (not shelf or combo[2] == shelf))


def _remember_candidate(memory: dict[str, Any], stamp: str) -> None:
    """Nhớ MỌI mã tem đã nhìn thấy (theo thứ tự gần nhất) để lúc mở khóa chọn đúng cuốn, không chỉ cuốn cuối."""
    cands = memory.get("_stamp_candidates")
    if not isinstance(cands, list):
        cands = []
    cands = [c for c in cands if c != stamp] + [stamp]
    memory["_stamp_candidates"] = cands[-12:]


def _stamp_for_combo(memory: Mapping[str, Any], combo: str, extra: str = "") -> str:
    """Mã tem DUY NHẤT trong các mã đã xem khớp tổ hợp bánh số (kèm số ngăn kệ đã xác thực); "" nếu không chắc."""
    if len(combo) != 3:
        return ""
    shelf = str(((memory.get("verified_facts") or {}).get("shelf_clue") or {}).get("value") or "")
    pool = list(memory.get("_stamp_candidates") or [])
    if extra and extra not in pool:
        pool.append(extra)
    hits = {st for st in pool if _matches_combo(st, combo, shelf)}
    return hits.pop() if len(hits) == 1 else ""


def _track_stamp(
    memory: dict[str, Any],
    text: str,
    signals: list[str],
    step: int,
    *,
    refs: list[Mapping[str, Any]] | None = None,
    events: Mapping[str, bool] | None = None,
) -> None:
    lines = text.splitlines() + signals
    unlocked = _has_unlock_evidence(lines)
    # Mã tem chỉ nằm trong danh sách lựa chọn của ô chọn (vd. Quầy Thu Ngân) KHÔNG phải mã đã nhìn thấy trên sách.
    option_stamps = {o for r in refs or [] for o in _STAMP_RE.findall(" ".join(map(str, r.get("options") or [])))}

    # Ứng viên mã tem trên trang: ưu tiên dòng "đang cầm", rồi tới mã đầu tiên thấy được.
    holding = _HOLDING_RE.search(text)
    cand: tuple[str, str] | None = None
    if holding:
        cand = (holding.group(1), _line_of(text, holding.start(), holding.end()))
    else:
        m2 = next((mm for mm in _STAMP_RE.finditer(text) if mm.group(0) not in option_stamps), None)
        if m2:
            cand = (m2.group(0), _line_of(text, m2.start(), m2.end()))
    if cand and not _is_active_fact(memory, "artifact_stamp"):
        _remember_candidate(memory, cand[0])

    combo = _read_wheels(text)
    if len(combo) == 3:
        memory["_last_wheels"] = combo
    # Runner có thể sang phòng ngay khi ổ khóa mở (không có bước quan sát "đã mở"): rời phòng với tổ hợp
    # bánh số khớp đúng một mã đã xem + bằng chứng đã mở phòng/mở chốt là bằng chứng ổ khóa đã mở bằng mã đó.
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    has_unlock_transition = bool(prog.get("rooms_completed")) or any(
        isinstance(a, Mapping)
        and a.get("ok")
        and re.search(r"mở chốt|mở khóa|unlock", _fold(str(a.get("name") or "")))
        for a in (memory.get("tried_actions_log") or [])
    )
    if not unlocked and (events or {}).get("room_changed") and has_unlock_transition and not _is_active_fact(memory, "artifact_stamp"):
        st = _stamp_for_combo(memory, str(memory.get("_last_wheels") or ""))
        if st:
            _put_verified(memory, "artifact_stamp", st, durability="durable",
                          channel="state_transition", step=step)
            _drop_unverified(memory, "artifact_stamp")
            memory["selected_stamp"] = st
            return

    if unlocked:
        chosen = _choose_unlocked_stamp(memory, text, cand, bool(holding))
        if not chosen:
            return
        stamp, exact = chosen
        if exact:
            _put_verified(memory, "artifact_stamp", stamp, durability="durable",
                          channel="dom_text", step=step, exact_text=exact)
        else:
            _put_verified(memory, "artifact_stamp", stamp, durability="durable",
                          channel="state_transition", step=step)
        _drop_unverified(memory, "artifact_stamp")
        memory["selected_stamp"] = stamp
        return

    if cand and not _is_active_fact(memory, "artifact_stamp"):
        # Ổ khóa chưa mở → chỉ là giả thuyết; không bao giờ ghi đè mã tem đã xác thực.
        _put_unverified(memory, "artifact_stamp", cand[0], step=step, exact_text=cand[1])

    # Bảo toàn mã tem runtime nạp sẵn (chạy lẻ Quầy Thu Ngân): phản chiếu sang khóa chuẩn của nhóm.
    pre = memory.get("selected_stamp")
    if pre and "artifact_stamp" not in memory["verified_facts"]:
        _put_verified(memory, "artifact_stamp", str(pre), durability="durable",
                      channel="state_transition", step=step)


def _choose_unlocked_stamp(
    memory: dict[str, Any], text: str, cand: tuple[str, str] | None, holding: bool,
) -> tuple[str, str] | None:
    """Chọn mã tem để thăng cấp khi ổ khóa vừa mở → (mã, exact_text hoặc "" nếu suy ra)."""
    # 1) Trang ghi rõ "Ấn bản đang cầm: LC-xx" → bằng chứng trực tiếp.
    if cand and holding:
        return cand
    # 2) Đối chiếu tổ hợp bánh số đang hiện với các mã đã xem (+ số ngăn kệ đã xác thực).
    st = _stamp_for_combo(memory, _read_wheels(text) or str(memory.get("_last_wheels") or ""),
                          extra=cand[0] if cand else "")
    if st:
        return (st, cand[1]) if cand and cand[0] == st else (st, "")
    # 3) Dự phòng: mã đang thấy trên trang, rồi tới giả thuyết gần nhất.
    if cand:
        return cand
    prev = next((x for x in reversed(memory["unverified_hypotheses"])
                 if isinstance(x, dict) and x.get("key") == "artifact_stamp"), None)
    return (str(prev.get("value") or ""), "") if prev and prev.get("value") else None


def _is_active_fact(memory: Mapping[str, Any], key: str) -> bool:
    e = (memory.get("verified_facts") or {}).get(key)
    return isinstance(e, Mapping) and e.get("status") == "verified_active"


def _form_controls(refs: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [r for r in refs if r.get("role") in ("textbox", "combobox", "checkbox", "radio")
            or r.get("tag") in ("input", "select", "textarea")]


def _fp(r: Mapping[str, Any]) -> str:
    return str(r.get("fingerprint") or f"{r.get('role', '')}|{r.get('name', '')}|{r.get('region', '')}")


def _track_form_status(
    memory: dict[str, Any],
    refs: list[Mapping[str, Any]],
    alerts: list[str],
    events: Mapping[str, bool],
    step: int,
) -> None:
    """Nhóm D: hạ `form_status` khi có LỖI MỚI trên biểu mẫu; nâng lại khi đã điền lại các ô bị báo lỗi.

    Banner cũ và cờ `aria-invalid` cũ vẫn nằm trên trang tới lần bấm gửi kế tiếp (trang chỉ kiểm lại khi
    submit), nên chỉ tính là lỗi khi chúng MỚI xuất hiện — giống cách runtime bật `alert_appeared`.
    """
    controls = _form_controls(refs)
    invalid_fps = sorted({_fp(r) for r in controls
                          if r.get("aria_invalid") and str(r.get("aria_invalid")).lower() != "false"})
    vf = memory["verified_facts"]
    cur = vf.get("form_status") if isinstance(vf.get("form_status"), dict) else None
    # Trạng thái biểu mẫu là dữ kiện tạm (ephemeral) của TỪNG PHÒNG: hết hạn khi sang phòng mới. Runner cũng
    # đánh số bước lại từ 1 ở mỗi phòng, nên bước lùi về trước mốc cũ cũng nghĩa là đã sang phòng khác.
    if cur is not None and (
        events.get("room_changed") or step < int((cur.get("evidence") or {}).get("step") or 0)
    ):
        vf.pop("form_status", None)
        memory["_form_dirty"] = False
        cur = None
    known_invalid = set((cur or {}).get("invalid_fps") or [])
    alert_sig = sorted({_fold(a).strip() for a in alerts if a.strip()})
    new_alert_text = bool(alert_sig) and (cur is None or cur.get("alert_sig") != alert_sig)
    new_invalid = bool(set(invalid_fps) - known_invalid)

    # Alert ở phòng không có biểu mẫu (vd. nhập sai ổ khóa) không được làm bẩn trạng thái form.
    form_err = bool(controls) and bool(
        events.get("form_rebuilt") or events.get("alert_appeared") or new_invalid or new_alert_text
    )

    def _stamp_sigs() -> None:
        vf["form_status"]["alert_sig"] = alert_sig
        vf["form_status"]["invalid_fps"] = sorted(known_invalid | set(invalid_fps))

    if form_err:
        _put_verified(memory, "form_status", "needs_refill", durability="ephemeral",
                      channel="state_transition", step=step, status="needs_reverify")
        _stamp_sigs()
        # Các ô cần điền lại: ô đang báo aria-invalid (nếu trang chỉ ra), nếu không thì ít nhất 1 ô.
        vf["form_status"]["refill_targets"] = invalid_fps
        memory["_form_dirty"] = True
        return

    if not (cur is not None and cur.get("status") == "needs_reverify"):
        return
    since = int((cur.get("evidence") or {}).get("step") or 0)
    if step <= since:
        return
    refilled = {
        str(a.get("fingerprint") or "")
        for a in memory.get("tried_actions_log") or []
        if isinstance(a, Mapping) and a.get("ok") and int(a.get("step") or 0) > since
        and str(a.get("action_type") or a.get("type") or "").lower() in _FILL_TYPES
    }
    targets = set(cur.get("refill_targets") or [])
    refilled_enough = targets <= refilled if targets else bool(refilled)
    # Hoặc biểu mẫu hiện lại sạch hẳn: có ô nhập, không banner, không ô aria-invalid.
    clean_form = bool(controls) and not alert_sig and not invalid_fps
    if clean_form or refilled_enough:
        _put_verified(memory, "form_status", "refilled", durability="ephemeral",
                      channel="state_transition", step=step, status="verified_active")
        _stamp_sigs()  # banner / aria-invalid cũ còn đó không làm hạ lại
        memory["_form_dirty"] = False
