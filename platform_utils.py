"""
Windows yardimcilari.

Tum isletim sistemine ozgu isler (dosya/URL acma, pano, tus gonderme,
konsol kodlamasi, ses calma) burada toplanir.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
import webbrowser

IS_WIN = sys.platform == "win32"

# Konsol penceresi acilmasini engelle (Windows)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WIN else 0


def setup_console_encoding() -> None:
    """Windows konsolunda Turkce karakter / emoji yazdirirken cokmeyi engeller."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is None:
            # pythonw.exe ile calisirken stdout/stderr None olur
            try:
                setattr(sys, stream_name, open(os.devnull, "w", encoding="utf-8"))
            except Exception:
                pass
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if IS_WIN:
        try:
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        except Exception:
            pass


def enable_dpi_awareness() -> None:
    """Yuksek DPI ekranlarda bulanik/yanlis boyutlu pencereyi onler."""
    if not IS_WIN:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def run_hidden(args, **kwargs) -> subprocess.CompletedProcess:
    """subprocess.run — Windows'ta konsol penceresi acmaz, UTF-8 cozer."""
    if IS_WIN:
        kwargs.setdefault("creationflags", NO_WINDOW)
    if kwargs.get("text") or kwargs.get("universal_newlines"):
        kwargs.setdefault("encoding", "utf-8")
        kwargs.setdefault("errors", "replace")
    return subprocess.run(args, **kwargs)


def powershell(script: str, timeout: int = 15) -> tuple[bool, str]:
    """PowerShell komutu calistirir -> (basarili_mi, cikti)."""
    if not IS_WIN:
        return False, "PowerShell yalnizca Windows'ta kullanilabilir."
    prefix = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';"
    try:
        result = run_hidden(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", prefix + script],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "PowerShell zaman asimina ugradi."
    except Exception as exc:
        return False, str(exc)
    out = (result.stdout or "").strip()
    if result.returncode != 0:
        return False, (result.stderr or out or "PowerShell hatasi").strip()
    return True, out


def open_target(target: str) -> None:
    """URL, dosya, klasor veya URI'yi varsayilan uygulamayla acar."""
    try:
        os.startfile(target)  # type: ignore[attr-defined]
        return
    except OSError:
        pass
    if target.lower().startswith(("http://", "https://")):
        webbrowser.open(target)
        return
    raise OSError(f"Acilamadi: {target}")


def open_url(url: str) -> None:
    """URL'yi varsayilan tarayicida acar."""
    try:
        if webbrowser.open(url):
            return
    except Exception:
        pass
    open_target(url)


# ── Pano ─────────────────────────────────────────────────────────────────────
def copy_to_clipboard(text: str) -> tuple[bool, str]:
    try:
        return _win_set_clipboard(text), "ok"
    except Exception as exc:
        return False, f"Panoya kopyalanamadi: {exc}"


def _win_set_clipboard(text: str) -> bool:
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]

    data = (text or "").replace("\r\n", "\n").replace("\n", "\r\n")
    raw = data.encode("utf-16-le") + b"\x00\x00"

    opened = False
    for _ in range(10):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.05)
    if not opened:
        raise RuntimeError("Pano acilamadi")
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
        if not handle:
            raise RuntimeError("Bellek ayrilamadi")
        ptr = kernel32.GlobalLock(handle)
        ctypes.memmove(ptr, raw, len(raw))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            raise RuntimeError("Pano verisi yazilamadi")
        return True
    finally:
        user32.CloseClipboard()


# ── Tus gonderme (SendInput) ─────────────────────────────────────────────────
VK = {
    "enter": 0x0D, "tab": 0x09, "space": 0x20, "down": 0x28, "up": 0x26,
    "left": 0x25, "right": 0x27, "esc": 0x1B, "ctrl": 0x11, "shift": 0x10,
    "alt": 0x12, "f": 0x46, "a": 0x41, "v": 0x56, "l": 0x4C, "k": 0x4B,
}

_KEYEVENTF_KEYUP = 0x0002


def _keybd(vk: int, up: bool = False) -> None:
    flags = _KEYEVENTF_KEYUP if up else 0
    ctypes.windll.user32.keybd_event(vk, 0, flags, 0)


def send_keys(*combo: str) -> bool:
    """send_keys('ctrl','v') gibi kombinasyonu veya tek tusu gonderir."""
    if not IS_WIN:
        return False
    try:
        codes = [VK[name.lower()] for name in combo]
        for code in codes:
            _keybd(code)
        time.sleep(0.03)
        for code in reversed(codes):
            _keybd(code, up=True)
        return True
    except Exception:
        return False


def foreground_window_info() -> tuple[int, str, str]:
    """(hwnd, pencere_basligi, islem_adi) dondurur."""
    if not IS_WIN:
        return 0, "", ""
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0, "", ""
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    title = buf.value

    process_name = ""
    try:
        import psutil  # type: ignore

        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        process_name = psutil.Process(pid.value).name()
    except Exception:
        pass
    return int(hwnd), title, process_name


def wait_for_foreground(keyword: str, timeout: float = 8.0) -> bool:
    """On plandaki pencere basligi/islem adi `keyword` icerene kadar bekler."""
    keyword = keyword.lower()
    end = time.time() + timeout
    while time.time() < end:
        _, title, proc = foreground_window_info()
        if keyword in title.lower() or keyword in proc.lower():
            return True
        time.sleep(0.25)
    return False


def focus_window_by_title(keyword: str) -> bool:
    """Basligi `keyword` iceren ilk gorunur pencereyi one getirir."""
    if not IS_WIN:
        return False
    user32 = ctypes.windll.user32
    found: list[int] = []
    keyword = keyword.lower()

    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if keyword in buf.value.lower():
            found.append(hwnd)
            return False
        return True

    try:
        user32.EnumWindows(EnumProc(_cb), 0)
    except Exception:
        return False
    if not found:
        return False
    hwnd = found[0]
    try:
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        # Alt tusu hilesi: SetForegroundWindow kisitlamasini asar
        _keybd(VK["alt"])
        user32.SetForegroundWindow(hwnd)
        _keybd(VK["alt"], up=True)
        return True
    except Exception:
        return False


# ── Ses calma (MCI — ek paket gerektirmez, mp3 destekler) ────────────────────
class McIProcess:
    """subprocess.Popen benzeri arayuz: poll(), terminate(), kill(), wait()."""

    _counter = 0
    _counter_lock = threading.Lock()

    def __init__(self, path: str, volume: float = 0.2):
        with McIProcess._counter_lock:
            McIProcess._counter += 1
            self.pid = McIProcess._counter
        self._alias = f"jarvis_snd_{self.pid}"
        self._winmm = ctypes.windll.winmm
        self._lock = threading.Lock()
        self._closed = False
        self._started = False
        self.returncode = None

        ok = self._send(f'open "{path}" type mpegvideo alias {self._alias}')
        if not ok:
            self._finish()
            raise OSError("Ses dosyasi acilamadi")
        vol = int(max(0.0, min(1.0, volume)) * 1000)
        self._send(f"setaudio {self._alias} volume to {vol}")
        if not self._send(f"play {self._alias}"):
            self._finish()
            raise OSError("Ses calinamadi")
        self._started = True

    def _send(self, command: str, want_result: bool = False):
        buf = ctypes.create_unicode_buffer(128)
        err = self._winmm.mciSendStringW(command, buf, 127, 0)
        if want_result:
            return buf.value if err == 0 else ""
        return err == 0

    def _finish(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._send(f"stop {self._alias}")
            self._send(f"close {self._alias}")
        except Exception:
            pass
        if self.returncode is None:
            self.returncode = 0

    def poll(self):
        if self._closed:
            return self.returncode
        mode = self._send(f"status {self._alias} mode", want_result=True)
        if mode == "playing":
            return None
        self._finish()
        return self.returncode

    def terminate(self):
        self._finish()

    kill = terminate

    def wait(self, timeout=None):
        end = None if timeout is None else time.time() + timeout
        while self.poll() is None:
            if end is not None and time.time() > end:
                raise subprocess.TimeoutExpired("mci", timeout)
            time.sleep(0.05)
        return self.returncode


# ── Türkçe tarih adları (Windows'ta locale'e bağlı kalmadan) ─────────────────
TR_DAYS = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
TR_MONTHS = ["", "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
             "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


def tr_date(now=None, with_day: bool = False, with_year: bool = True) -> str:
    import datetime as _dt
    now = now or _dt.datetime.now()
    text = f"{now.day} {TR_MONTHS[now.month]}" + (f" {now.year}" if with_year else "")
    return f"{text}, {TR_DAYS[now.weekday()]}" if with_day else text


def tr_upper(text: str) -> str:
    return text.replace("i", "İ").replace("ı", "I").upper()
