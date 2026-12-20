# Haşim Can Yılmaz tarafından yapılmıştır
from __future__ import annotations

import io
import json
import mimetypes
import os
import subprocess
import tempfile
import time
from pathlib import Path

from google import genai
from google.genai import errors, types
from PIL import Image, ImageStat

from app_config import get_app_config_value



VISION_MODELS = (
    "models/gemini-2.0-flash",
    "models/gemini-2.5-flash-lite",
    "models/gemini-2.5-flash",
)
VISION_MAX_DIMENSION = 1800
VISION_MAX_INLINE_BYTES = 5_500_000


def _screen_permission_message() -> str:
    return (
        "Ekran goruntusu alinamadi veya bos geldi. Korumali (DRM) bir pencere "
        "ya da yonetici olarak calisan bir uygulama acik olabilir. "
        "Baska bir pencereye gecip tekrar dene."
    )


# ── Windows ekran yakalama ───────────────────────────────────────────────────
def _win_capture_active_window() -> tuple[bool, str]:
    """Aktif (JARVIS'in kendisi degilse) pencerenin goruntusunu alir -> (ok, json)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    dwmapi = ctypes.windll.dwmapi
    my_pid = os.getpid()

    def window_pid(hwnd) -> int:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def window_title(hwnd) -> str:
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value

    def is_cloaked(hwnd) -> bool:
        cloaked = wintypes.DWORD(0)
        try:
            dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        except Exception:
            return False
        return bool(cloaked.value)

    def usable(hwnd) -> bool:
        if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return False
        if window_pid(hwnd) == my_pid or is_cloaked(hwnd):
            return False
        if not window_title(hwnd).strip():
            return False
        return True

    target = user32.GetForegroundWindow()
    if not usable(target):
        # Z sirasinda JARVIS disindaki ilk uygun pencereyi bul
        GW_HWNDNEXT = 2
        candidate = user32.GetTopWindow(None)
        target = 0
        while candidate:
            if usable(candidate):
                target = candidate
                break
            candidate = user32.GetWindow(candidate, GW_HWNDNEXT)
    if not target:
        return True, json.dumps({"ok": False, "error": "no_window", "detail": "Analiz edilecek aktif pencere bulunamadi."})

    rect = wintypes.RECT()
    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    if dwmapi.DwmGetWindowAttribute(target, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
        user32.GetWindowRect(target, ctypes.byref(rect))
    width = max(0, rect.right - rect.left)
    height = max(0, rect.bottom - rect.top)
    if width < 20 or height < 20:
        return True, json.dumps({"ok": False, "error": "bad_bounds", "detail": "Pencere boyutu gecersiz."})

    image = None

    # 1) PrintWindow — pencere baska bir pencerenin altinda kalsa bile icerigi alir
    try:
        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        full = wintypes.RECT()
        user32.GetWindowRect(target, ctypes.byref(full))
        fw, fh = max(1, full.right - full.left), max(1, full.bottom - full.top)

        hdc_screen = user32.GetDC(None)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, fw, fh)
        old = gdi32.SelectObject(hdc_mem, hbmp)
        PW_RENDERFULLCONTENT = 0x2
        ok_pw = user32.PrintWindow(target, hdc_mem, PW_RENDERFULLCONTENT)

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = fw
        bmi.biHeight = -fh  # ust-alt
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        buffer = ctypes.create_string_buffer(fw * fh * 4)
        gdi32.GetDIBits(hdc_mem, hbmp, 0, fh, buffer, ctypes.byref(bmi), 0)
        gdi32.SelectObject(hdc_mem, old)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)

        if ok_pw:
            captured = Image.frombuffer("RGBA", (fw, fh), buffer, "raw", "BGRA", 0, 1).convert("RGB")
            # Golge/cerceve payini kirp (extended frame bounds'a gore)
            off_l = max(0, rect.left - full.left)
            off_t = max(0, rect.top - full.top)
            captured = captured.crop((off_l, off_t, min(fw, off_l + width), min(fh, off_t + height)))
            image = captured
    except Exception:
        image = None

    # 2) Yedek: ekrandan dikdortgen yakala
    if image is None or _pil_looks_blank(image):
        try:
            from PIL import ImageGrab
            image = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom), all_screens=True)
        except Exception as exc:
            return True, json.dumps({"ok": False, "error": "capture_failed", "detail": f"Ekran goruntusu alinamadi: {exc}"})

    handle = tempfile.NamedTemporaryFile(prefix="jarvis-screen-", suffix=".png", delete=False)
    out_path = Path(handle.name)
    handle.close()
    image.save(out_path, format="PNG")

    owner = ""
    try:
        import psutil
        owner = psutil.Process(window_pid(target)).name()
        if owner.lower().endswith(".exe"):
            owner = owner[:-4]
    except Exception:
        pass

    return True, json.dumps({
        "ok": True,
        "image_path": str(out_path),
        "owner_name": owner,
        "window_title": window_title(target),
        "bounds": {"x": rect.left, "y": rect.top, "width": width, "height": height},
        "detail": "",
    }, ensure_ascii=False)


def _pil_looks_blank(img) -> bool:
    try:
        extrema = ImageStat.Stat(img.convert("RGB")).extrema
        return max(channel[1] for channel in extrema) <= 8
    except Exception:
        return False


def _run_helper(mode: str, timeout: int = 20) -> tuple[bool, str]:
    if mode != "capture_active_window":
        return False, f"Bilinmeyen helper modu: {mode}"
    return _win_capture_active_window()


def _parse_capture_payload(raw: str) -> tuple[bool, str, dict | None]:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return False, "Gecersiz ekran helper yaniti alindi.", None

    if not isinstance(payload, dict):
        return False, "Ekran helper verisi beklenen formatta degil.", None

    if not payload.get("ok", False):
        detail = str(payload.get("detail") or payload.get("error") or "Ekran goruntusu alinamadi.")
        low = detail.lower()
        if "permission" in low or "not permitted" in low or "screen recording" in low:
            return False, _screen_permission_message(), None
        if str(payload.get("error") or "").lower() == "permission_denied":
            return False, _screen_permission_message(), None
        return False, detail, None

    image_path = str(payload.get("image_path", "")).strip()
    if not image_path:
        return False, "Ekran goruntusu dosya yolu alinamadi.", None

    meta = {
        "image_path": image_path,
        "owner_name": str(payload.get("owner_name", "")).strip(),
        "window_title": str(payload.get("window_title", "")).strip(),
        "bounds": payload.get("bounds") or {},
        "detail": str(payload.get("detail", "")).strip(),
    }
    return True, "", meta


def _image_looks_blank(image_path: Path) -> bool:
    try:
        with Image.open(image_path) as img:
            sample = img.convert("RGB")
            stat = ImageStat.Stat(sample)
            means = stat.mean
            extrema = stat.extrema
            max_seen = max(channel[1] for channel in extrema)
            mean_total = sum(means) / max(1, len(means))
            return max_seen <= 8 or mean_total <= 3
    except Exception:
        return False


def _build_image_part(image_path: Path) -> types.Part:
    mime_type, _ = mimetypes.guess_type(str(image_path))
    if not mime_type:
        mime_type = "image/png"

    try:
        with Image.open(image_path) as img:
            work = img.copy()
        if work.mode not in {"RGB", "L"}:
            work = work.convert("RGB")

        if max(work.size) > VISION_MAX_DIMENSION:
            work.thumbnail((VISION_MAX_DIMENSION, VISION_MAX_DIMENSION), Image.Resampling.LANCZOS)

        png_buffer = io.BytesIO()
        work.save(png_buffer, format="PNG", optimize=True)
        png_bytes = png_buffer.getvalue()
        if len(png_bytes) <= VISION_MAX_INLINE_BYTES:
            return types.Part.from_bytes(data=png_bytes, mime_type="image/png")

        jpg_buffer = io.BytesIO()
        rgb = work.convert("RGB") if work.mode != "RGB" else work
        rgb.save(jpg_buffer, format="JPEG", quality=88, optimize=True)
        return types.Part.from_bytes(data=jpg_buffer.getvalue(), mime_type="image/jpeg")
    except Exception:
        return types.Part.from_bytes(
            data=image_path.read_bytes(),
            mime_type=mime_type,
        )


def _vision_prompt(query: str, owner_name: str, window_title: str) -> str:
    label = window_title or owner_name or "aktif pencere"
    user_query = (query or "Ekranda ne var?").strip()
    return (
        "Sen Windows uzerinde JARVIS icin ekran analizi yapan bir goruntu yorumlayicisisin.\n"
        "Asagidaki ekran goruntusu aktif pencereye ait.\n"
        f"Pencere baglami: {label}\n\n"
        "Gorevlerin:\n"
        "1. Pencerenin genel amacini 1-2 cumlede acikla.\n"
        "2. Gorunen onemli metinleri, hata mesajlarini, butonlari, basliklari ve durum etiketlerini oku.\n"
        "3. Kullanici sorusunu bu goruntuye gore dogrudan cevapla.\n"
        "4. Eger bir hata, uyari veya dikkat edilmesi gereken bir sey varsa bunu ayri ve net belirt.\n"
        "5. Uydurma yapma. Emin olmadigin kisimlarda bunu soyle.\n\n"
        f"Kullanici sorusu: {user_query}\n\n"
        "Yaniti Turkce ver. Gereksiz uzun olma, ama okunabilir detay ver."
    )


def _extract_response_text(response) -> str:
    text = str(getattr(response, "text", "") or "").strip()
    if text:
        return text

    candidates = getattr(response, "candidates", None) or []
    chunks: list[str] = []
    for candidate in candidates:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            part_text = str(getattr(part, "text", "") or "").strip()
            if part_text:
                chunks.append(part_text)
    return "\n".join(chunk for chunk in chunks if chunk).strip()


def _is_transient_vision_error(exc: Exception) -> bool:
    if isinstance(exc, (errors.ServerError, TimeoutError)):
        return True

    message = str(exc or "").lower()
    transient_markers = (
        "503",
        "429",
        "deadline",
        "timed out",
        "timeout",
        "unavailable",
        "temporarily unavailable",
        "service unavailable",
        "internal error",
        "busy",
        "overloaded",
        "resource exhausted",
        "try again later",
        "backend error",
        "connection reset",
    )
    return any(marker in message for marker in transient_markers)


def _is_model_unavailable_error(exc: Exception) -> bool:
    message = str(exc or "").lower()
    markers = ("404", "not found", "no longer available", "is not supported", "deprecated", "does not exist")
    return any(marker in message for marker in markers)


def _is_quota_vision_error(exc: Exception) -> bool:
    message = str(exc or "").lower()
    quota_markers = (
        "quota",
        "rate limit",
        "resource exhausted",
        "too many requests",
        "quota exceeded",
        "limit exceeded",
        "billing",
    )
    return any(marker in message for marker in quota_markers)


def _friendly_vision_error(exc: Exception) -> str:
    if _is_quota_vision_error(exc):
        return "Gemini vision istegi kota veya hiz limitine takildi. Biraz bekleyip tekrar dene ya da API planini kontrol et."
    if _is_transient_vision_error(exc):
        return "Gemini vision servisi su anda yogun veya gecici olarak ulasilamiyor. Biraz sonra tekrar dene."
    return f"Gemini vision istegi basarisiz oldu: {exc}"


def _analyze_with_gemini(query: str, image_path: Path, owner_name: str, window_title: str) -> str:
    api_key = str(get_app_config_value("gemini_api_key", "") or "").strip()
    if not api_key:
        return "Gemini API anahtari eksik oldugu icin ekran analizi yapilamadi."

    prompt = _vision_prompt(query, owner_name, window_title)
    client = genai.Client(api_key=api_key)
    image_part = _build_image_part(image_path)
    retry_delays = (0.9, 1.8, 3.0)
    last_error: Exception | None = None

    def run_models(models) -> str | None:
        nonlocal last_error
        for model_name in models:
            for attempt, delay in enumerate(retry_delays, start=1):
                try:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=[types.Part.from_text(text=prompt), image_part],
                        config=types.GenerateContentConfig(temperature=0.2),
                    )
                    merged = _extract_response_text(response)
                    if merged:
                        return merged
                    raise RuntimeError("Gemini gecerli bir ekran analizi metni dondurmedi.")
                except Exception as exc:
                    last_error = exc
                    if _is_model_unavailable_error(exc):
                        break  # bu model yok/kaldirilmis: siradakine gec
                    if attempt < len(retry_delays) and _is_transient_vision_error(exc):
                        time.sleep(delay)
                        continue
                    if _is_transient_vision_error(exc):
                        break
                    raise RuntimeError(_friendly_vision_error(exc)) from exc
        return None

    result = run_models(VISION_MODELS)
    if result:
        return result

    # Sabit modellerin hepsi kaldirilmissa: hesabin gercekte erisebildigi modelleri kesfet
    if last_error is not None and _is_model_unavailable_error(last_error):
        try:
            discovered = []
            for model in client.models.list():
                name = getattr(model, "name", "") or ""
                actions = getattr(model, "supported_actions", None) or []
                low = name.lower()
                if "flash" in low and "generateContent" in actions and not any(
                    bad in low for bad in ("live", "tts", "image", "audio", "embed", "thinking", "learnlm", "robotics")
                ):
                    discovered.append(name)
            discovered = [m for m in sorted(set(discovered), reverse=True) if m not in VISION_MODELS][:4]
        except Exception:
            discovered = []
        result = run_models(discovered)
        if result:
            return result

    assert last_error is not None
    raise RuntimeError(_friendly_vision_error(last_error))


def analyze_screen(query: str, target: str = "active_window") -> str:
    target = (target or "active_window").strip().lower()
    if target != "active_window":
        return "Screen Vision v1 yalnizca aktif pencere analizini destekliyor."

    ok, raw = _run_helper("capture_active_window", timeout=20)
    if not ok:
        low = raw.lower()
        if "permission" in low or "screen recording" in low:
            return _screen_permission_message()
        return f"Ekran goruntusu alinamadi: {raw}"

    parsed_ok, detail, payload = _parse_capture_payload(raw)
    if not parsed_ok:
        return detail

    assert payload is not None
    image_path = Path(payload["image_path"])
    owner_name = str(payload.get("owner_name", "") or "").strip()
    window_title = str(payload.get("window_title", "") or "").strip()

    try:
        if not image_path.exists():
            return "Ekran goruntusu dosyasi bulunamadi. Tekrar dene."
        if image_path.stat().st_size <= 0:
            return (
                "Ekran goruntusu bos geldi. Bu genelde ekran kaydi izni olmadiginda "
                "veya korumali bir pencere acikken olur. " + _screen_permission_message()
            )
        if _image_looks_blank(image_path):
            return (
                "Ekran goruntusu siyah veya bos gorunuyor. Bu, ekran kaydi izni eksik oldugunda "
                "ya da korumali bir uygulama acikken olabilir. " + _screen_permission_message()
            )
        try:
            analysis = _analyze_with_gemini(query, image_path, owner_name, window_title)
        except Exception as exc:
            prefix = f"{owner_name} / {window_title}".strip(" /")
            if prefix:
                return (
                    f"Ekran goruntusu alindi ({prefix}) ama analiz tamamlanamadi: {exc}"
                )
            return f"Ekran goruntusu alindi ama analiz tamamlanamadi: {exc}"

        if owner_name or window_title:
            title = " / ".join(part for part in (owner_name, window_title) if part).strip()
            if title:
                return f"[Aktif pencere: {title}]\n{analysis}"
        return analysis
    finally:
        try:
            if image_path.exists():
                image_path.unlink()
        except Exception:
            pass
