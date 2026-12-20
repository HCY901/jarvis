"""
Yerel takvim / animsatici deposu — Windows'ta takvim/animsatici icin kullanilir.

Veriler memory/calendar_store.json dosyasinda tutulur. calendar.py ve
reminders.py'nin kullandigi helper protokolunu (ayni JSON cikti
bicimi) birebir taklit eder.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import uuid
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
STORE_PATH = BASE_DIR / "memory" / "calendar_store.json"
DEFAULT_CALENDAR = "JARVIS"
DEFAULT_LIST = "JARVIS"

_lock = threading.RLock()


# ── Depolama ────────────────────────────────────────────────────────────────
def _load() -> dict:
    try:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("events", [])
            data.setdefault("reminders", [])
            return data
    except Exception:
        pass
    return {"events": [], "reminders": []}


def _save(data: dict) -> None:
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STORE_PATH)


# ── Yardimcilar ─────────────────────────────────────────────────────────────
_DATE_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%d.%m.%Y %H:%M",
    "%Y-%m-%d",
    "%d.%m.%Y",
)


def _parse_date(raw) -> dt.datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone().replace(tzinfo=None)
        return parsed
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _has_time(raw) -> bool:
    text = str(raw or "").strip()
    return ":" in text


def _ts(value: dt.datetime) -> int:
    return int(value.timestamp())


def _norm(text: str) -> str:
    table = str.maketrans("ığüşöçİĞÜŞÖÇ", "igusocIGUSOC")
    return " ".join(str(text or "").translate(table).lower().split())


def _fail(error: str, detail: str, **extra) -> dict:
    out = {"ok": False, "error": error, "detail": detail}
    out.update(extra)
    return out


def _event_view(item: dict) -> dict:
    return {
        "start_ts": int(item.get("start_ts", 0)),
        "end_ts": int(item.get("end_ts", 0)),
        "calendar": item.get("calendar", DEFAULT_CALENDAR),
        "title": item.get("title", "Adsiz etkinlik"),
        "location": item.get("location", ""),
        "notes": item.get("notes", ""),
        "all_day": bool(item.get("all_day", False)),
    }


# ── Etkinlikler ─────────────────────────────────────────────────────────────
def _list_events(mode: str, payload: dict | None) -> dict:
    now = dt.datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)

    if mode == "tomorrow":
        start = today + dt.timedelta(days=1)
        end = start + dt.timedelta(days=1)
    elif mode == "week":
        start, end = today, today + dt.timedelta(days=7)
    elif mode == "next":
        start, end = now, now + dt.timedelta(days=30)
    elif mode == "agenda":
        start, end = now, now + dt.timedelta(days=3)
    elif mode == "range":
        start = _parse_date((payload or {}).get("start_iso"))
        end = _parse_date((payload or {}).get("end_iso"))
        if not start or not end:
            return _fail("invalid_range", "Takvim tarih araligi gecersiz.")
        if end <= start:
            return _fail("invalid_range", "Takvim bitis tarihi baslangictan sonra olmali.")
    else:
        start, end = today, today + dt.timedelta(days=1)

    s_ts, e_ts = _ts(start), _ts(end)
    with _lock:
        events = _load()["events"]
    matched = [
        _event_view(ev) for ev in events
        if int(ev.get("start_ts", 0)) < e_ts and int(ev.get("end_ts", 0)) > s_ts
    ]
    matched.sort(key=lambda ev: ev["start_ts"])
    return {"ok": True, "events": matched}


def _create_event(payload: dict) -> dict:
    title = str(payload.get("title", "")).strip()
    if not title:
        return _fail("missing_title", "Etkinlik basligi bos olamaz.")

    start_raw = payload.get("start_iso", "")
    start = _parse_date(start_raw)
    if not start:
        return _fail("invalid_start_date", "Etkinlik baslangic tarihi gecersiz.")

    all_day = bool(payload.get("all_day", False)) or not _has_time(start_raw)
    end_raw = str(payload.get("end_iso", "") or "").strip()

    if all_day:
        start = start.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + dt.timedelta(days=1)
        if end_raw:
            parsed_end = _parse_date(end_raw)
            if parsed_end and parsed_end > start:
                end = parsed_end
    elif end_raw:
        end = _parse_date(end_raw)
        if not end:
            return _fail("invalid_end_date", "Etkinlik bitis tarihi gecersiz.")
        if end <= start:
            return _fail("invalid_range", "Etkinlik bitis tarihi baslangictan sonra olmali.")
    else:
        end = start + dt.timedelta(hours=1)

    item = {
        "id": uuid.uuid4().hex,
        "start_ts": _ts(start),
        "end_ts": _ts(end),
        "calendar": str(payload.get("calendar_name", "") or "").strip() or DEFAULT_CALENDAR,
        "title": title,
        "location": str(payload.get("location", "") or "").strip(),
        "notes": str(payload.get("notes", "") or "").strip(),
        "all_day": all_day,
    }
    with _lock:
        data = _load()
        data["events"].append(item)
        _save(data)
    return {"ok": True, "created": _event_view(item)}


def _delete_event(payload: dict) -> dict:
    title = str(payload.get("title", "")).strip()
    if not title:
        return _fail("missing_title", "Silinecek etkinlik basligi bos olamaz.")

    calendar_name = _norm(payload.get("calendar_name", ""))
    delete_all = bool(payload.get("delete_all_matches", False))
    start = _parse_date(payload.get("start_iso", ""))

    now = dt.datetime.now()
    if start:
        range_start = start.replace(hour=0, minute=0, second=0, microsecond=0)
        range_end = range_start + dt.timedelta(days=1)
    else:
        range_start = now - dt.timedelta(days=30)
        range_end = now + dt.timedelta(days=365)
    s_ts, e_ts = _ts(range_start), _ts(range_end)

    with _lock:
        data = _load()
        candidates = [
            ev for ev in data["events"]
            if int(ev.get("start_ts", 0)) < e_ts and int(ev.get("end_ts", 0)) > s_ts
            and (not calendar_name or _norm(ev.get("calendar", "")) == calendar_name)
        ]
        wanted = _norm(title)
        exact = [ev for ev in candidates if _norm(ev.get("title", "")) == wanted]
        partial = [ev for ev in candidates if wanted in _norm(ev.get("title", ""))]
        matched = exact or partial
        matched.sort(key=lambda ev: ev.get("start_ts", 0))

        if not matched:
            return _fail("not_found", "Silinecek etkinligi bulamadim.")
        if len(matched) > 1 and not delete_all:
            # Saat verilmisse en yakin eslesmeyi sec
            if start and _has_time(payload.get("start_iso", "")):
                target = _ts(start)
                closest = min(matched, key=lambda ev: abs(int(ev["start_ts"]) - target))
                if abs(int(closest["start_ts"]) - target) <= 1800:
                    matched = [closest]
            if len(matched) > 1:
                return _fail(
                    "multiple_matches",
                    "Ayni ada sahip birden fazla etkinlik buldum. Tarih veya saat belirtirsen dogru kaydi silebilirim.",
                    matches=[_event_view(ev) for ev in matched[:5]],
                )

        ids = {ev["id"] for ev in matched}
        data["events"] = [ev for ev in data["events"] if ev.get("id") not in ids]
        _save(data)
    return {"ok": True, "deleted": _event_view(matched[0])}


# ── Animsaticilar ───────────────────────────────────────────────────────────
def _priority(value) -> int:
    if isinstance(value, int) and value in (0, 1, 5, 9):
        return value
    text = str(value or "").strip().lower()
    if text in ("high", "yuksek", "yüksek", "important", "onemli", "önemli"):
        return 1
    if text in ("medium", "orta", "normal"):
        return 5
    if text in ("low", "dusuk", "düşük"):
        return 9
    return 0


def _reminder_view(item: dict) -> dict:
    return {
        "title": item.get("title", "Adsiz animsatici"),
        "list_name": item.get("list_name", DEFAULT_LIST),
        "notes": item.get("notes", ""),
        "completed": bool(item.get("completed", False)),
        "priority": int(item.get("priority", 0) or 0),
        "due_ts": int(item.get("due_ts", 0) or 0),
        "all_day": bool(item.get("all_day", False)),
    }


def _list_reminders(payload: dict) -> dict:
    query = str(payload.get("query", "") or "upcoming").lower()
    limit = max(1, min(20, int(payload.get("limit", 8) or 8)))
    list_name = _norm(payload.get("list_name", ""))

    now = dt.datetime.now()
    now_ts = _ts(now)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_ts = _ts(today)
    tomorrow_ts = _ts(today + dt.timedelta(days=1))
    week_ts = _ts(now + dt.timedelta(days=7))

    with _lock:
        items = [r for r in _load()["reminders"] if not r.get("completed")]
    if list_name:
        items = [r for r in items if _norm(r.get("list_name", "")) == list_name]

    def due(r) -> int:
        return int(r.get("due_ts", 0) or 0)

    if query == "today":
        items = [r for r in items if due(r) and today_ts <= due(r) < tomorrow_ts]
    elif query == "overdue":
        items = [r for r in items if due(r) and due(r) < now_ts]
    elif query == "next":
        items = [r for r in items if due(r) and due(r) >= now_ts]
    elif query == "all":
        pass
    else:
        items = [r for r in items if due(r) and now_ts <= due(r) <= week_ts]

    items.sort(key=lambda r: (due(r) == 0, due(r), str(r.get("title", "")).lower()))
    final_limit = 1 if query == "next" else limit
    return {"ok": True, "reminders": [_reminder_view(r) for r in items[:final_limit]]}


def _create_reminder(payload: dict) -> dict:
    title = str(payload.get("title", "")).strip()
    if not title:
        return _fail("missing_title", "Animsatici basligi bos olamaz.")

    due_raw = str(payload.get("due_iso", "") or "").strip()
    due_ts = 0
    all_day = bool(payload.get("all_day", False))
    if due_raw:
        due = _parse_date(due_raw)
        if not due:
            return _fail("invalid_due_date", "Animsatici tarihi gecersiz.")
        if not _has_time(due_raw):
            all_day = True
        if all_day:
            # Tum gun animsatici: gun icinde kalmasi icin 09:00 olarak saklanir
            due = due.replace(hour=9, minute=0, second=0, microsecond=0)
        due_ts = _ts(due)

    item = {
        "id": uuid.uuid4().hex,
        "title": title,
        "list_name": str(payload.get("list_name", "") or "").strip() or DEFAULT_LIST,
        "notes": str(payload.get("notes", "") or "").strip(),
        "completed": False,
        "priority": _priority(payload.get("priority", "")),
        "due_ts": due_ts,
        "all_day": all_day and bool(due_ts),
    }
    with _lock:
        data = _load()
        data["reminders"].append(item)
        _save(data)
    return {"ok": True, "created": _reminder_view(item)}


# ── Giris noktasi ───────────────────────────────────────────────────────────
def run_local_helper(mode: str, payload: dict | None = None) -> tuple[bool, str]:
    """Takvim/animsatici islemlerini calistirir: (basarili, json_metni) dondurur."""
    try:
        if mode in ("today", "tomorrow", "week", "next", "agenda", "range"):
            result = _list_events(mode, payload)
        elif mode == "create_event":
            result = _create_event(payload or {})
        elif mode == "delete_event":
            result = _delete_event(payload or {})
        elif mode == "reminders_list":
            result = _list_reminders(payload or {})
        elif mode == "create_reminder":
            result = _create_reminder(payload or {})
        else:
            result = _fail("unknown_mode", f"Bilinmeyen islem: {mode}")
    except Exception as exc:  # pragma: no cover - beklenmeyen hata
        result = _fail("internal_error", f"Yerel takvim hatasi: {exc}")
    return True, json.dumps(result, ensure_ascii=False)
