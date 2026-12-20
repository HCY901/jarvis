"""
Uygulama açma — Windows (Başlat menüsü / PATH / URI şemaları).
Haşim Can Yılmaz tarafından yapılmıştır
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

from platform_utils import powershell


# Kısa isim → (Windows hedefi). Hedef bir exe adı, URI şeması veya komut olabilir.
WIN_ALIASES = {
    "chrome":            "chrome",
    "google chrome":     "chrome",
    "edge":              "msedge",
    "microsoft edge":    "msedge",
    "safari":            "msedge",           # Windows'ta Safari yok → Edge
    "firefox":           "firefox",
    "terminal":          "wt",
    "windows terminal":  "wt",
    "powershell":        "powershell",
    "cmd":               "cmd",
    "komut istemi":      "cmd",
    "iterm":             "wt",
    "iterm2":            "wt",
    "finder":            "explorer",
    "explorer":          "explorer",
    "dosya gezgini":     "explorer",
    "dosyalar":          "explorer",
    "spotify":           "spotify:",
    "vscode":            "code",
    "vs code":           "code",
    "code":              "code",
    "visual studio code": "code",
    "notion":            "notion",
    "slack":             "slack",
    "discord":           "discord",
    "whatsapp":          "whatsapp:",
    "telegram":          "telegram",
    "zoom":              "zoom",
    "mail":              "outlookmail:",
    "posta":             "outlookmail:",
    "calendar":          "outlookcal:",
    "takvim":            "outlookcal:",
    "notes":             "notepad",
    "notlar":            "notepad",
    "not defteri":       "notepad",
    "notepad":           "notepad",
    "music":             "mswindowsmusic:",
    "müzik":             "mswindowsmusic:",
    "photos":            "ms-photos:",
    "fotoğraflar":       "ms-photos:",
    "maps":              "bingmaps:",
    "haritalar":         "bingmaps:",
    "calculator":        "calc",
    "hesap makinesi":    "calc",
    "hesap makinası":    "calc",
    "system preferences": "ms-settings:",
    "system settings":   "ms-settings:",
    "settings":          "ms-settings:",
    "ayarlar":           "ms-settings:",
    "activity monitor":  "taskmgr",
    "aktivite monitörü": "taskmgr",
    "görev yöneticisi":  "taskmgr",
    "task manager":      "taskmgr",
    "preview":           "ms-photos:",
    "önizleme":          "ms-photos:",
    "textedit":          "notepad",
    "numbers":           "excel",
    "excel":             "excel",
    "pages":             "winword",
    "word":              "winword",
    "keynote":           "powerpnt",
    "powerpoint":        "powerpnt",
    "figma":             "figma",
    "postman":           "postman",
    "docker":            "docker desktop",
    "paint":             "mspaint",
    "kamera":            "microsoft.windows.camera:",
    "camera":            "microsoft.windows.camera:",
    "saat":              "ms-clock:",
    "clock":             "ms-clock:",
    "xcode":             "devenv",
}

# Windows'ta bilinen exe konumları (PATH'te olmayan yaygın uygulamalar)
def _known_exe_paths() -> dict[str, list[str]]:
    local = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    appdata = os.environ.get("APPDATA", "")
    return {
        "chrome":  [rf"{pf}\Google\Chrome\Application\chrome.exe",
                    rf"{pf86}\Google\Chrome\Application\chrome.exe",
                    rf"{local}\Google\Chrome\Application\chrome.exe"],
        "msedge":  [rf"{pf86}\Microsoft\Edge\Application\msedge.exe",
                    rf"{pf}\Microsoft\Edge\Application\msedge.exe"],
        "firefox": [rf"{pf}\Mozilla Firefox\firefox.exe",
                    rf"{pf86}\Mozilla Firefox\firefox.exe"],
        "code":    [rf"{local}\Programs\Microsoft VS Code\Code.exe",
                    rf"{pf}\Microsoft VS Code\Code.exe"],
        "discord": [rf"{local}\Discord\Update.exe"],
        "slack":   [rf"{local}\slack\slack.exe"],
        "notion":  [rf"{local}\Programs\Notion\Notion.exe"],
        "telegram": [rf"{appdata}\Telegram Desktop\Telegram.exe"],
        "zoom":    [rf"{appdata}\Zoom\bin\Zoom.exe",
                    rf"{pf}\Zoom\bin\Zoom.exe"],
        "spotify": [rf"{appdata}\Spotify\Spotify.exe"],
        "excel":   [rf"{pf}\Microsoft Office\root\Office16\EXCEL.EXE",
                    rf"{pf86}\Microsoft Office\root\Office16\EXCEL.EXE"],
        "winword": [rf"{pf}\Microsoft Office\root\Office16\WINWORD.EXE",
                    rf"{pf86}\Microsoft Office\root\Office16\WINWORD.EXE"],
        "powerpnt": [rf"{pf}\Microsoft Office\root\Office16\POWERPNT.EXE",
                     rf"{pf86}\Microsoft Office\root\Office16\POWERPNT.EXE"],
    }


def _launch_exe(path: str) -> bool:
    try:
        subprocess.Popen([path], close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        return True
    except Exception:
        return False


def _try_start(target: str) -> bool:
    """Windows'ta bir hedefi (URI, exe adı, yol) açmayı dener."""
    # URI şemaları (ms-settings:, spotify:, whatsapp: ...)
    if re.match(r"^[a-z][a-z0-9.+-]+:$", target, re.IGNORECASE) and len(target) > 2:
        try:
            os.startfile(target)  # type: ignore[attr-defined]
            return True
        except OSError:
            return False

    # Bilinen kurulum yolları
    for path in _known_exe_paths().get(target.lower(), []):
        if os.path.exists(path):
            if path.lower().endswith("update.exe"):
                # Discord gibi Squirrel uygulamaları
                name = Path(path).parent.name + ".exe"
                try:
                    subprocess.Popen([path, "--processStart", name])
                    return True
                except Exception:
                    continue
            if _launch_exe(path):
                return True

    # PATH üzerinde
    found = shutil.which(target)
    if found and _launch_exe(found):
        return True

    # Windows 'start' çözümlemesi (App Paths kayıt defteri dahil)
    try:
        os.startfile(target)  # type: ignore[attr-defined]
        return True
    except OSError:
        pass
    return False


def _escape_ps(text: str) -> str:
    return text.replace("'", "''")


def _start_menu_launch(name: str) -> str | None:
    """Başlat menüsündeki uygulamalar (Store dahil) içinde ada göre arar ve açar."""
    script = (
        f"$n='{_escape_ps(name)}';"
        "$m=Get-StartApps | Where-Object { $_.Name -like \"*$n*\" } | "
        "Sort-Object { $_.Name.Length } | Select-Object -First 1;"
        "if($m){ Start-Process explorer.exe \"shell:AppsFolder\\$($m.AppID)\"; $m.Name }"
    )
    ok, out = powershell(script, timeout=20)
    if ok and out.strip():
        return out.strip().splitlines()[-1].strip()
    return None


def _open_windows(app_name: str) -> str:
    normalized = app_name.lower().strip()
    target = WIN_ALIASES.get(normalized)

    if target and _try_start(target):
        return f"{app_name} açıldı."

    # Doğrudan ad / yol ile dene
    if not target:
        direct = app_name.strip().strip('"')
        if os.path.exists(direct):
            try:
                os.startfile(direct)  # type: ignore[attr-defined]
                return f"{app_name} açıldı."
            except OSError:
                pass
        if re.fullmatch(r"[\w .+-]+", direct) and _try_start(direct):
            return f"{app_name} açıldı."

    # Başlat menüsü araması (Microsoft Store uygulamaları dahil)
    launched = _start_menu_launch(app_name if not target else normalized)
    if launched:
        return f"{launched} açıldı."
    if target and target.lower() != normalized:
        launched = _start_menu_launch(target.rstrip(":"))
        if launched:
            return f"{launched} açıldı."

    return f"'{app_name}' bulunamadı veya açılamadı."


def open_app(app_name: str) -> str:
    """Uygulamayı açar, başarı/hata mesajı döndürür."""
    if not app_name or not app_name.strip():
        return "Uygulama adı belirtilmedi."
    try:
        return _open_windows(app_name)
    except subprocess.TimeoutExpired:
        return f"'{app_name}' açılırken zaman aşımı."
    except Exception as e:
        return f"Hata: {e}"
