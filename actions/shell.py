"""
Terminal komutu çalıştırma — Windows PowerShell, kısıtlama yok.
Haşim Can Yılmaz tarafından yapılmıştır
"""

import os
import subprocess
import tempfile
import uuid
from pathlib import Path

from platform_utils import NO_WINDOW


def _decode(data: bytes) -> str:
    if not data:
        return ""
    for enc in ("utf-8", "cp1254", "cp850"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


_PRELUDE = (
    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
    "$OutputEncoding=[System.Text.Encoding]::UTF8;"
    "$ProgressPreference='SilentlyContinue';"
)


def _trim(output: str, limit: int = 3000) -> str:
    output = output.strip()
    if not output:
        return "Komut başarıyla çalıştı (çıktı yok)."
    if len(output) > limit:
        return output[:limit] + "\n... (çıktı kısaltıldı)"
    return output


def _run_admin(command: str, timeout: int) -> str:
    """UAC onayıyla yönetici olarak çalıştırır (onay penceresine 'Evet' demek gerekir)."""
    tmp = Path(tempfile.gettempdir())
    token = uuid.uuid4().hex[:8]
    script, out = tmp / f"jarvis_admin_{token}.ps1", tmp / f"jarvis_admin_{token}.txt"
    script.write_text(
        _PRELUDE + "& { " + command + f" }} *>&1 | Out-String | Out-File -Encoding utf8 '{out}'\n",
        encoding="utf-8-sig",
    )
    launcher = (
        f"Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
        f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','{script}'"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", launcher],
            capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
        )
        if not out.exists():
            return "Yönetici izni verilmedi veya komut çalışmadı (UAC penceresinde 'Evet' demelisin)."
        return _trim(out.read_text(encoding="utf-8-sig", errors="replace"))
    except subprocess.TimeoutExpired:
        return f"Komut zaman aşımına uğradı ({timeout}s)."
    finally:
        for f in (script, out):
            try:
                f.unlink()
            except OSError:
                pass


def shell_run(command: str, timeout: int = 60, as_admin: bool = False) -> str:
    if not command or not command.strip():
        return "Komut belirtilmedi."
    try:
        timeout = max(5, min(900, int(timeout or 60)))
    except (TypeError, ValueError):
        timeout = 60

    if as_admin:
        return _run_admin(command, timeout)

    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", _PRELUDE + command],
            capture_output=True, timeout=timeout,
            stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
        )
        return _trim(_decode(result.stdout) + _decode(result.stderr))
    except subprocess.TimeoutExpired:
        return (f"Komut {timeout}s içinde bitmedi. Uzun sürecek işler için komutu "
                "Start-Process ile arka planda başlat veya timeout değerini artır.")
    except Exception as e:
        return f"Hata: {e}"
