"""
Windows entegrasyonu: pano, bildirim, otomatik başlatma, tema, parlaklık, pil, pencere yönetimi
ve zamanı gelen animsatıcı/etkinlikler için bildirim zamanlayıcısı.
Haşim Can Yılmaz tarafından yapılmıştır
"""

from __future__ import annotations

import ctypes
import datetime as dt
import json
import sys
import threading
import time
from pathlib import Path

from platform_utils import powershell, copy_to_clipboard

BASE_DIR = Path(__file__).resolve().parent.parent
_RUN_KEY = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
_PERS_KEY = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


# ── Bildirim ────────────────────────────────────────────────────────────────
def toast(title: str, message: str) -> str:
    script = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] | Out-Null
$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$n = $t.GetElementsByTagName('text')
$n.Item(0).AppendChild($t.CreateTextNode({_ps_quote(title)})) | Out-Null
$n.Item(1).AppendChild($t.CreateTextNode({_ps_quote(message)})) | Out-Null
$app = '{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($t))
'ok'
"""
    ok, out = powershell(script, timeout=20)
    return "Bildirim gösterildi." if ok and "ok" in out else f"Bildirim gösterilemedi: {out[:200]}"


# ── Pano ────────────────────────────────────────────────────────────────────
def clipboard_get() -> str:
    ok, out = powershell("Get-Clipboard -Raw", timeout=10)
    text = (out or "").strip()
    if not ok:
        return f"Pano okunamadı: {out[:200]}"
    return text[:6000] if text else "Pano şu an boş (ya da içinde metin yok)."


# ── Otomatik başlatma ───────────────────────────────────────────────────────
def _launch_command() -> str:
    run_bat = BASE_DIR / "run.bat"
    return f'"{run_bat}"'


def autostart(enable: bool | None) -> str:
    if enable is None:
        ok, out = powershell(f"(Get-ItemProperty -Path {_ps_quote(_RUN_KEY)} -Name JARVIS -ErrorAction SilentlyContinue).JARVIS")
        return "Windows ile otomatik başlatma: AÇIK" if ok and out.strip() else "Windows ile otomatik başlatma: KAPALI"
    if enable:
        cmd = _launch_command()
        ok, out = powershell(f"Set-ItemProperty -Path {_ps_quote(_RUN_KEY)} -Name JARVIS -Value {_ps_quote(cmd)}")
        return "JARVIS artık Windows açılınca kendiliğinden başlayacak." if ok else f"Ayarlanamadı: {out[:200]}"
    ok, out = powershell(f"Remove-ItemProperty -Path {_ps_quote(_RUN_KEY)} -Name JARVIS -ErrorAction SilentlyContinue")
    return "Otomatik başlatma kapatıldı." if ok else f"Kapatılamadı: {out[:200]}"


# ── Tema / parlaklık / pil ──────────────────────────────────────────────────
def theme(mode: str) -> str:
    mode = (mode or "").lower()
    if mode not in ("dark", "light", "toggle", "koyu", "acik", "açık"):
        return "Tema için 'koyu' ya da 'açık' belirt."
    if mode == "toggle":
        ok, out = powershell(f"(Get-ItemProperty {_ps_quote(_PERS_KEY)}).AppsUseLightTheme")
        mode = "dark" if out.strip() == "1" else "light"
    value = 0 if mode in ("dark", "koyu") else 1
    ok, out = powershell(
        f"Set-ItemProperty -Path {_ps_quote(_PERS_KEY)} -Name AppsUseLightTheme -Value {value} -Type DWord;"
        f"Set-ItemProperty -Path {_ps_quote(_PERS_KEY)} -Name SystemUsesLightTheme -Value {value} -Type DWord")
    return ("Koyu" if value == 0 else "Açık") + " tema uygulandı." if ok else f"Tema değiştirilemedi: {out[:200]}"


def brightness(level: int | None) -> str:
    if level is None:
        ok, out = powershell("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness")
        return f"Parlaklık: %{out.strip()}" if ok and out.strip().isdigit() else "Parlaklık okunamadı (bu ekran yazılımla ayarı desteklemiyor olabilir)."
    level = max(0, min(100, int(level)))
    ok, out = powershell(
        "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)"
        f".WmiSetBrightness(1,{level})")
    if ok and "rror" not in out:
        return f"Parlaklık %{level} yapıldı."
    return "Parlaklık ayarlanamadı: bu ekran (harici monitör olabilir) yazılımla ayarı desteklemiyor. Monitörün kendi tuşlarını kullanmak gerekir."


def battery() -> str:
    ok, out = powershell(
        "$b=Get-CimInstance Win32_Battery; if($b){\"$($b.EstimatedChargeRemaining)|$($b.BatteryStatus)\"}else{'yok'}")
    out = out.strip()
    if not ok or out == "yok" or "|" not in out:
        return "Bu bilgisayarda pil yok (masaüstü) ya da pil bilgisi okunamadı."
    pct, status = out.split("|")[:2]
    charging = status.strip() in ("2", "6", "7", "8", "9")
    return f"Pil %{pct}, {'şarj oluyor' if charging else 'şarjda değil (pilden çalışıyor)'}."


# ── Pencereler ──────────────────────────────────────────────────────────────
def list_windows() -> list[tuple[int, str]]:
    user32 = ctypes.windll.user32
    found: list[tuple[int, str]] = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value.strip() and buf.value not in ("Program Manager",):
                    found.append((int(hwnd), buf.value))
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return found


def window_action(action: str, title: str) -> str:
    wins = list_windows()
    if action == "list":
        return "Açık pencereler:\n" + "\n".join(f"- {t}" for _, t in wins[:40]) if wins else "Açık pencere yok."
    needle = (title or "").casefold()
    if not needle:
        return "Hangi pencere? Başlıktan bir parça söyle."
    matches = [(h, t) for h, t in wins if needle in t.casefold()]
    if not matches:
        return f"'{title}' başlıklı açık pencere bulunamadı."
    user32 = ctypes.windll.user32
    hwnd, name = matches[0]
    cmds = {"minimize": 6, "maximize": 3, "restore": 9, "show": 9, "focus": 9}
    if action == "close":
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return f"'{name}' penceresi kapatılmak üzere kapatma isteği gönderildi."
    if action in cmds:
        user32.ShowWindow(hwnd, cmds[action])
        if action in ("focus", "show", "restore", "maximize"):
            user32.SetForegroundWindow(hwnd)
        return f"'{name}' penceresi: {action} uygulandı."
    return "Geçersiz pencere eylemi (list, minimize, maximize, restore, focus, close)."


# ── Ana giriş ───────────────────────────────────────────────────────────────
def windows_control(action: str, text: str = "", title: str = "", value: str = "") -> str:
    a = (action or "").strip().lower()
    try:
        if a == "clipboard_get":
            return clipboard_get()
        if a == "clipboard_set":
            ok, msg = copy_to_clipboard(text)
            return "Metin panoya kopyalandı." if ok else msg
        if a == "notify":
            return toast(title or "JARVIS", text or value or "Bildirim")
        if a == "autostart":
            v = (value or "").lower()
            return autostart(True if v in ("on", "ac", "aç", "true", "1") else False if v in ("off", "kapat", "false", "0") else None)
        if a == "theme":
            return theme(value)
        if a == "brightness":
            return brightness(int(value) if str(value).strip().isdigit() else None)
        if a == "battery":
            return battery()
        if a in ("windows", "list_windows"):
            return window_action("list", "")
        if a.startswith("window_"):
            return window_action(a[7:], title)
        return "Geçersiz eylem. Seçenekler: clipboard_get, clipboard_set, notify, autostart, theme, brightness, battery, windows, window_minimize/maximize/restore/focus/close."
    except Exception as exc:
        return f"İşlem başarısız: {exc}"


# ── Animsatıcı zamanlayıcısı ────────────────────────────────────────────────
_started = False


def start_alarm_loop(speak_cb=None) -> None:
    """Zamanı gelen animsatıcılar ve 10 dk sonraki etkinlikler için bildirim verir ve JARVIS'e söyletir."""
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_alarm_worker, args=(speak_cb,), daemon=True).start()


def _alarm_worker(speak_cb) -> None:
    from actions import local_store as ls
    while True:
        try:
            now = int(time.time())
            fired: list[str] = []
            with ls._lock:
                data = ls._load()
                changed = False
                for r in data["reminders"]:
                    due = int(r.get("due_ts", 0) or 0)
                    if due and not r.get("completed") and not r.get("fired") and due <= now <= due + 6 * 3600:
                        r["fired"] = True
                        changed = True
                        fired.append(f"Animsatıcı: {r.get('title', '')}")
                for ev in data["events"]:
                    st = int(ev.get("start_ts", 0) or 0)
                    if st and not ev.get("all_day") and not ev.get("warned") and st - 600 <= now < st:
                        ev["warned"] = True
                        changed = True
                        fired.append(f"{max(1, (st - now) // 60)} dakika sonra: {ev.get('title', '')}")
                if changed:
                    ls._save(data)
            for msg in fired:
                toast("JARVIS", msg)
                if speak_cb:
                    try:
                        speak_cb(msg)
                    except Exception:
                        pass
        except Exception:
            pass
        time.sleep(20)
