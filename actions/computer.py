"""
Bilgisayar kontrolü — klavye, fare, pencere, ses, güç ve sistem işlemleri.
Haşim Can Yılmaz tarafından yapılmıştır
"""

from __future__ import annotations

import ctypes
import subprocess
import time
from pathlib import Path

from actions.files import special_folder
from platform_utils import (
    NO_WINDOW,
    copy_to_clipboard,
    focus_window_by_title,
    foreground_window_info,
    send_keys,
)


def _gui():
    import pyautogui  # geç yükleme: yoksa diğer araçlar etkilenmesin
    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.05
    return pyautogui


_KEY_ALIASES = {
    "enter": "enter", "return": "enter", "esc": "esc", "escape": "esc", "tab": "tab", "boşluk": "space",
    "space": "space", "sil": "delete", "delete": "delete", "backspace": "backspace",
    "yukarı": "up", "aşağı": "down", "sol": "left", "sağ": "right",
    "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift", "win": "win", "windows": "win",
}


def _norm_key(key: str) -> str:
    k = key.strip().lower()
    return _KEY_ALIASES.get(k, k)


def computer_control(action: str, text: str = "", keys: str = "", x: int = 0, y: int = 0,
                     button: str = "left", clicks: int = 1, amount: int = 3, seconds: float = 1.0) -> str:
    action = (action or "").strip().lower()
    try:
        if action == "type_text":
            if not text:
                return "Yazılacak metin belirtilmedi."
            ok, detail = copy_to_clipboard(text)
            if not ok:
                return detail
            time.sleep(0.1)
            send_keys("ctrl", "v")
            return f"Yazıldı: {text[:60]}"

        if action in ("press", "hotkey"):
            combo = [_norm_key(k) for k in keys.replace(" ", "").split("+") if k] if "+" in keys else \
                    [_norm_key(k) for k in keys.split() if k]
            if not combo:
                return "Tuş belirtilmedi. Örn: keys='ctrl+c' veya 'enter'."
            gui = _gui()
            gui.hotkey(*combo) if len(combo) > 1 else gui.press(combo[0])
            return f"Tuş gönderildi: {'+'.join(combo)}"

        if action in ("click", "double_click", "right_click", "move", "drag_to"):
            gui = _gui()
            width, height = gui.size()
            if not (0 <= x < width and 0 <= y < height):
                return f"Koordinat ekran dışında (ekran {width}x{height})."
            if action == "move":
                gui.moveTo(x, y, duration=0.2)
            elif action == "drag_to":
                gui.dragTo(x, y, duration=0.4, button=button)
            else:
                n = 2 if action == "double_click" else max(1, min(3, int(clicks or 1)))
                gui.click(x, y, clicks=n, button="right" if action == "right_click" else button)
            return f"{action} yapıldı: ({x}, {y})"

        if action == "scroll":
            _gui().scroll(int(amount) * 120)
            return f"Kaydırıldı: {amount}"

        if action == "screen_size":
            w, h = _gui().size()
            return f"Ekran boyutu: {w}x{h}"

        if action == "mouse_position":
            p = _gui().position()
            return f"Fare konumu: ({p.x}, {p.y})"

        if action == "wait":
            time.sleep(max(0.0, min(30.0, float(seconds))))
            return "Beklendi."

        if action == "focus_window":
            if not text:
                return "Pencere başlığı (text) gerekli."
            return f"Pencere öne getirildi: {text}" if focus_window_by_title(text) else f"'{text}' başlıklı pencere bulunamadı."

        if action == "active_window":
            _, title, proc = foreground_window_info()
            return f"Aktif pencere: {title} ({proc})"

        if action == "list_windows":
            script = ("Get-Process | Where-Object { $_.MainWindowTitle } | "
                      "ForEach-Object { \"$($_.ProcessName): $($_.MainWindowTitle)\" }")
            r = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=15)
            return r.stdout.strip() or "Açık pencere bulunamadı."

        if action == "screenshot":
            path = special_folder("pictures") / f"jarvis_ekran_{time.strftime('%Y%m%d_%H%M%S')}.png"
            _gui().screenshot(str(path))
            return f"Ekran görüntüsü kaydedildi: {path}"

        # ── Ses / medya tuşları ─────────────────────────────────────────────
        media = {"volume_up": "volumeup", "volume_down": "volumedown", "volume_mute": "volumemute",
                 "media_play_pause": "playpause", "media_next": "nexttrack", "media_prev": "prevtrack"}
        if action in media:
            gui = _gui()
            repeat = max(1, min(25, int(amount or 1))) if action in ("volume_up", "volume_down") else 1
            for _ in range(repeat):
                gui.press(media[action])
            return f"Tamam: {action}"

        # ── Güç / oturum ────────────────────────────────────────────────────
        if action == "lock":
            ctypes.windll.user32.LockWorkStation()
            return "Ekran kilitlendi."
        if action == "sleep":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=NO_WINDOW)
            return "Bilgisayar uyku moduna geçiyor."
        if action in ("shutdown", "restart"):
            delay = max(5, min(600, int(seconds if seconds and seconds > 1 else 30)))
            flag = "/s" if action == "shutdown" else "/r"
            subprocess.run(["shutdown", flag, "/t", str(delay)], creationflags=NO_WINDOW)
            word = "kapanıyor" if action == "shutdown" else "yeniden başlatılıyor"
            return f"Bilgisayar {delay} saniye içinde {word}. İptal için 'iptal et' (cancel_shutdown) de."
        if action == "cancel_shutdown":
            subprocess.run(["shutdown", "/a"], creationflags=NO_WINDOW)
            return "Kapatma/yeniden başlatma iptal edildi."
        if action == "sign_out":
            subprocess.run(["shutdown", "/l"], creationflags=NO_WINDOW)
            return "Oturum kapatılıyor."

        return ("Bilinmeyen işlem. type_text | press | hotkey | click | double_click | right_click | move | drag_to | "
                "scroll | screen_size | mouse_position | wait | focus_window | active_window | list_windows | "
                "screenshot | volume_up | volume_down | volume_mute | media_play_pause | media_next | media_prev | "
                "lock | sleep | shutdown | restart | cancel_shutdown | sign_out")
    except ImportError:
        return "pyautogui kurulu değil: shell_run('pip install pyautogui') ile kur."
    except Exception as exc:
        return f"Bilgisayar kontrolü başarısız: {exc}"
