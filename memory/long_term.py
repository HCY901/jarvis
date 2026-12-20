"""
Uzun süreli hafıza: konuşmalar yalnızca bu bilgisayarda kaydedilir, eski oturumlar
özetlenir (Gemini metin modeliyle; anahtar yoksa basit özet) ve gerektiğinde aranır.
Haşim Can Yılmaz tarafından yapılmıştır
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
import unicodedata
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
LOG_FILE = BASE_DIR / "memory" / "conversations.jsonl"
EPISODES_FILE = BASE_DIR / "memory" / "episodes.json"
MAX_LOG_BYTES = 6 * 1024 * 1024
SESSION_ID = uuid.uuid4().hex[:10]
_lock = threading.RLock()


# ── Kayıt ───────────────────────────────────────────────────────────────────
def log_turn(role: str, text: str) -> None:
    text = " ".join((text or "").split())
    if not text or role not in ("user", "assistant"):
        return
    rec = {"t": dt.datetime.now().isoformat(timespec="seconds"), "s": SESSION_ID, "r": role, "x": text[:2000]}
    try:
        with _lock:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            if LOG_FILE.exists() and LOG_FILE.stat().st_size > MAX_LOG_BYTES:
                _trim_log()
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _trim_log() -> None:
    lines = LOG_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()
    LOG_FILE.write_text("\n".join(lines[len(lines) // 2:]) + "\n", encoding="utf-8")


def _read_log() -> list[dict]:
    out = []
    try:
        with open(LOG_FILE, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
    except FileNotFoundError:
        pass
    return out


def _load_episodes() -> dict:
    try:
        data = json.loads(EPISODES_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("episodes", [])
            data.setdefault("done_sessions", [])
            return data
    except Exception:
        pass
    return {"episodes": [], "done_sessions": []}


def _save_episodes(data: dict) -> None:
    EPISODES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = EPISODES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(EPISODES_FILE)


# ── Özetleme ────────────────────────────────────────────────────────────────
_MODELS = ("gemini-2.5-flash", "gemini-flash-latest", "gemini-2.0-flash")


def _transcript(turns: list[dict], limit: int = 12000) -> str:
    lines = [("Kullanıcı: " if t["r"] == "user" else "JARVIS: ") + t["x"] for t in turns]
    text = "\n".join(lines)
    return text if len(text) <= limit else text[:limit // 2] + "\n...\n" + text[-limit // 2:]


def _fallback_summary(turns: list[dict]) -> dict:
    user_lines = [t["x"] for t in turns if t["r"] == "user"]
    head = " / ".join(x[:90] for x in user_lines[:4])
    return {"summary": f"Kullanıcı şunları konuştu: {head}" if head else "", "facts": {}}


def _gemini_summary(turns: list[dict], api_key: str) -> dict | None:
    try:
        from google import genai
    except Exception:
        return None
    prompt = (
        "Aşağıdaki sesli asistan konuşmasını özetle. SADECE geçerli JSON döndür:\n"
        '{"summary": "2-4 cümlelik Türkçe özet (kim ne istedi, ne yapıldı, açık kalan iş)", '
        '"facts": {"kisa_anahtar": "kullanıcı hakkında kalıcı bilgi (tercih, aile, iş, proje, alışkanlık)"}}\n'
        "facts yalnızca açıkça söylenen, kalıcı değeri olan bilgileri içersin; yoksa boş {} bırak.\n\n"
        + _transcript(turns)
    )
    client = genai.Client(api_key=api_key)
    for model in _MODELS:
        try:
            resp = client.models.generate_content(model=model, contents=prompt)
            raw = (resp.text or "").strip()
            raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
            data = json.loads(raw)
            if isinstance(data, dict) and str(data.get("summary", "")).strip():
                facts = data.get("facts") if isinstance(data.get("facts"), dict) else {}
                return {"summary": str(data["summary"]).strip(), "facts": facts}
        except Exception:
            continue
    return None


def summarize_pending(api_key: str = "") -> int:
    """Önceki oturumları özetler. Arka plan iş parçacığında çağrılmalıdır. Özetlenen oturum sayısını döndürür."""
    sessions: dict[str, list[dict]] = {}
    for rec in _read_log():
        sessions.setdefault(rec.get("s", ""), []).append(rec)
    with _lock:
        state = _load_episodes()
    done = set(state["done_sessions"])
    count = 0
    for sid, turns in sessions.items():
        if sid == SESSION_ID or sid in done or sum(1 for t in turns if t["r"] == "user") < 1:
            continue
        result = (_gemini_summary(turns, api_key) if api_key else None) or _fallback_summary(turns)
        if result["summary"]:
            with _lock:
                state = _load_episodes()
                state["episodes"].append({
                    "id": sid, "date": turns[0]["t"], "summary": result["summary"],
                    "turns": len(turns),
                })
                state["episodes"] = state["episodes"][-400:]
                state["done_sessions"] = (state["done_sessions"] + [sid])[-800:]
                _save_episodes(state)
            _store_facts(result.get("facts", {}))
            count += 1
        else:
            with _lock:
                state = _load_episodes()
                state["done_sessions"].append(sid)
                _save_episodes(state)
    return count


def _store_facts(facts: dict) -> None:
    if not facts:
        return
    try:
        from memory.memory_manager import update_memory
        clean = {}
        for k, v in list(facts.items())[:8]:
            k = re.sub(r"[^a-z0-9_]+", "_", _norm(str(k))).strip("_")[:40]
            v = " ".join(str(v).split())[:200]
            if k and v:
                clean[k] = {"value": v}
        if clean:
            update_memory({"learned": clean})
    except Exception:
        pass


def start_background_summary(api_key: str) -> None:
    threading.Thread(target=lambda: _safe(summarize_pending, api_key), daemon=True).start()


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return None


# ── Arama / bağlam ──────────────────────────────────────────────────────────
def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").casefold().replace("ı", "i"))
    return "".join(c for c in text if not unicodedata.combining(c))


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", _norm(text)) if len(t) >= 3]


def _day(iso: str) -> str:
    try:
        return dt.datetime.fromisoformat(iso).strftime("%d.%m.%Y %H:%M")
    except Exception:
        return iso


def recent_context(n: int = 6) -> str:
    eps = _load_episodes()["episodes"][-n:]
    if not eps:
        return ""
    lines = ["[ÖNCEKİ KONUŞMALARIN ÖZETİ — gerektiğinde 'daha önce' diye hatırla, uydurma]"]
    lines += [f"  {_day(e['date'])}: {e['summary']}" for e in eps]
    return "\n".join(lines)


def recall(query: str, limit: int = 8) -> str:
    toks = _tokens(query)
    hits: list[tuple[int, str]] = []
    for e in _load_episodes()["episodes"]:
        score = sum(1 for t in toks if t in _norm(e["summary"]))
        if score or not toks:
            hits.append((score + 1, f"[Özet {_day(e['date'])}] {e['summary']}"))
    for r in _read_log():
        score = sum(1 for t in toks if t in _norm(r["x"]))
        if toks and score:
            who = "Sen" if r["r"] == "user" else "JARVIS"
            hits.append((score, f"[{_day(r['t'])}] {who}: {r['x'][:240]}"))
    if not hits:
        return "Geçmiş konuşmalarda bununla ilgili kayıt bulunamadı."
    hits.sort(key=lambda h: -h[0])
    return "\n".join(h[1] for h in hits[:limit])


def clear_history() -> str:
    with _lock:
        for p in (LOG_FILE, EPISODES_FILE):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
    return "Konuşma geçmişi ve özetler silindi."
