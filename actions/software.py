"""
Program kurma / kaldırma / güncelleme — winget ile.
Haşim Can Yılmaz tarafından yapılmıştır
"""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
from pathlib import Path

from actions.files import special_folder
from platform_utils import NO_WINDOW

# Uzun işler bitince çağrılır (main.py bağlar): notify("mesaj")
notify = None

_AGREE = ["--accept-package-agreements", "--accept-source-agreements"]
_ID_RE = re.compile(r"^(?P<name>.+?)\s{2,}(?P<id>[A-Za-z0-9][\w.\-+]*\.[\w.\-+]+)\s")


def _winget(args: list[str], timeout: int) -> tuple[int, str]:
    exe = shutil.which("winget")
    if not exe:
        return -1, "winget bulunamadı (Microsoft Store'dan 'Uygulama Yükleyicisi'ni güncelle)."
    result = subprocess.run(
        [exe, *args], capture_output=True, timeout=timeout,
        stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
    )
    text = (result.stdout or b"").decode("utf-8", errors="replace") + (result.stderr or b"").decode("utf-8", errors="replace")
    # İlerleme çubuğu / spinner satırlarını temizle
    lines = [ln.rstrip() for ln in text.replace("\r", "\n").split("\n")]
    lines = [ln for ln in lines if ln.strip() and not re.fullmatch(r"[\s\-\\|/█▒░\d.%KMGB/ ]+", ln.strip())]
    return result.returncode, "\n".join(lines)


def _first_match(query: str) -> tuple[str, str] | None:
    code, out = _winget(["search", query, "--source", "winget", *_AGREE[1:]], 60)
    for line in out.splitlines():
        m = _ID_RE.match(line)
        if m and m.group("id").lower() != "id":
            return m.group("name").strip(), m.group("id")
    return None


def _do_install(query: str, package_id: str) -> str:
    chosen_id = package_id
    label = package_id or query
    if not chosen_id:
        match = _first_match(query)
        if not match:
            return f"'{query}' için winget'te paket bulunamadı. Resmi indirme adresini söylersen indirip açarım."
        label, chosen_id = match
    code, out = _winget(["install", "--id", chosen_id, "--exact", "--silent", *_AGREE], 1800)
    tail = "\n".join(out.splitlines()[-4:])
    low = out.lower()
    if code == 0 or "successfully installed" in low or "başarıyla yüklendi" in low:
        return f"{label} ({chosen_id}) kuruldu."
    if "already installed" in low or "zaten yüklü" in low or "no available upgrade" in low:
        return f"{label} zaten yüklü."
    return f"{label} kurulamadı (kod {code}): {tail}"


def _do_uninstall(query: str, package_id: str) -> str:
    args = ["uninstall", "--silent", *_AGREE[1:]]
    args += ["--id", package_id, "--exact"] if package_id else [query]
    code, out = _winget(args, 900)
    tail = "\n".join(out.splitlines()[-4:])
    if code == 0:
        return f"{package_id or query} kaldırıldı."
    return f"{package_id or query} kaldırılamadı (kod {code}): {tail}"


def _do_upgrade(query: str, package_id: str) -> str:
    if not (query or package_id):
        code, out = _winget(["upgrade", "--all", "--silent", *_AGREE], 3600)
    else:
        args = ["upgrade", "--silent", *_AGREE]
        args += ["--id", package_id, "--exact"] if package_id else [query]
        code, out = _winget(args, 1800)
    return f"Güncelleme bitti (kod {code}): " + "\n".join(out.splitlines()[-4:])


def _background(label: str, fn, *args) -> str:
    def runner():
        try:
            msg = fn(*args)
        except subprocess.TimeoutExpired:
            msg = f"{label} zaman aşımına uğradı."
        except Exception as exc:
            msg = f"{label} başarısız: {exc}"
        if notify:
            try:
                notify(msg)
            except Exception:
                pass

    threading.Thread(target=runner, daemon=True).start()
    return f"{label} arka planda başladı. Bitince haber vereceğim."


def _download_and_run(url: str, run: bool) -> str:
    import requests
    name = Path(url.split("?", 1)[0]).name or "indirilen_dosya"
    dest = special_folder("downloads") / name
    with requests.get(url, stream=True, timeout=30, headers={"User-Agent": "Mozilla/5.0"}) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(1 << 20):
                fh.write(chunk)
    if run:
        import os
        os.startfile(str(dest))  # type: ignore[attr-defined]
        return f"İndirildi ve çalıştırıldı: {dest} (kurulum penceresi açıldıysa ilerle)."
    return f"İndirildi: {dest}"


def install_program(action: str = "install", name: str = "", package_id: str = "",
                    url: str = "", wait: bool = False) -> str:
    action = (action or "install").strip().lower()
    name = (name or "").strip()
    package_id = (package_id or "").strip()

    try:
        if action == "search":
            if not name:
                return "Aranacak program adı gerekli."
            code, out = _winget(["search", name, "--source", "winget", *_AGREE[1:]], 60)
            return "\n".join(out.splitlines()[:14]) or "Sonuç bulunamadı."

        if action == "list":
            code, out = _winget(["list", *([name] if name else []), *_AGREE[1:]], 90)
            return "\n".join(out.splitlines()[:30]) or "Kayıt bulunamadı."

        if action in ("download", "download_and_run"):
            if not url:
                return "İndirme adresi (url) gerekli."
            return _download_and_run(url, run=(action == "download_and_run"))

        if action in ("install", "uninstall", "upgrade"):
            if action != "upgrade" and not (name or package_id):
                return "Program adı veya paket kimliği gerekli."
            fn = {"install": _do_install, "uninstall": _do_uninstall, "upgrade": _do_upgrade}[action]
            label = {"install": "Kurulum", "uninstall": "Kaldırma", "upgrade": "Güncelleme"}[action]
            if wait:
                return fn(name, package_id)
            return _background(f"{label} ({package_id or name or 'tümü'})", fn, name, package_id)

        return "Bilinmeyen işlem. install | uninstall | upgrade | search | list | download | download_and_run kullan."
    except subprocess.TimeoutExpired:
        return "İşlem zaman aşımına uğradı."
    except Exception as exc:
        return f"Program işlemi başarısız: {exc}"
