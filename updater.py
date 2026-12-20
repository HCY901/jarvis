"""
Otomatik güncelleme — GitHub deposundan yeni sürümü kontrol eder, indirir ve uygular.
Haşim Can Yılmaz tarafından yapılmıştır

Korunanlar (güncellemede ASLA değiştirilmez): config/api_keys.json, memory/*.json, venv, .git
Hata olursa değiştirilen dosyalar yedekten geri yüklenir.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import requests

REPO = "HCY901/jarvis"
BRANCH = "main"
BASE_DIR = Path(__file__).resolve().parent
VERSION_FILE = BASE_DIR / "version.txt"

RAW_VERSION_URL = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/version.txt"
ZIP_URL = f"https://github.com/{REPO}/archive/refs/heads/{BRANCH}.zip"

# Göreli yol (zip içindeki) bu öneklerle başlıyorsa güncellemede atlanır
PROTECTED_PREFIXES = ("venv/", ".git/", "config/api_keys.json", "memory/", "__pycache__/", ".update_backup/")
# memory/ klasöründe yalnızca kod dosyaları güncellenebilir
MEMORY_CODE_FILES = {"memory/__init__.py", "memory/memory_manager.py",
                     "memory/memory.example.json", "memory/phone_book.example.json"}


def _parse(version: str) -> tuple[int, ...]:
    parts = []
    for piece in (version or "0").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits or 0))
    return tuple(parts)


def local_version(base: Path = BASE_DIR) -> str:
    try:
        return (base / "version.txt").read_text(encoding="utf-8").strip() or "0.0.0"
    except Exception:
        return "0.0.0"


def check_for_update(timeout: int = 8) -> str | None:
    """Yeni sürüm varsa sürüm numarasını döndürür, yoksa/ağ yoksa None."""
    try:
        resp = requests.get(RAW_VERSION_URL, timeout=timeout, headers={"Cache-Control": "no-cache"})
        if resp.status_code != 200:
            return None
        remote = resp.text.strip().splitlines()[0].strip()
        if remote and _parse(remote) > _parse(local_version()):
            return remote
    except Exception:
        pass
    return None


def check_status(timeout: int = 10) -> tuple[str, str]:
    """('update', yeni_surum) | ('current', surum) | ('error', mesaj)"""
    try:
        resp = requests.get(RAW_VERSION_URL, timeout=timeout, headers={"Cache-Control": "no-cache"})
    except Exception as exc:
        return "error", f"İnternete/GitHub'a ulaşılamadı ({type(exc).__name__})."
    if resp.status_code == 404:
        return "error", "Güncelleme deposu bulunamadı (henüz yayımlanmamış olabilir)."
    if resp.status_code != 200:
        return "error", f"GitHub yanıtı beklenmedik: {resp.status_code}"
    remote = (resp.text.strip().splitlines() or [""])[0].strip()
    if remote and _parse(remote) > _parse(local_version()):
        return "update", remote
    return "current", local_version()


def _is_protected(rel: str) -> bool:
    if rel in MEMORY_CODE_FILES or (rel.startswith("memory/") and rel.endswith(".py")):
        return False  # memory/ içindeki tüm .py kod dosyaları güncellenir (yeni dosyalar dahil)
    return any(rel == p.rstrip("/") or rel.startswith(p) for p in PROTECTED_PREFIXES)


def apply_update(target: Path = BASE_DIR, log=print, zip_url: str = ZIP_URL) -> tuple[bool, str]:
    """Yeni sürümü indirir ve target klasörüne uygular. (başarılı_mı, mesaj) döndürür."""
    backup_dir = target / ".update_backup"
    changed: list[tuple[Path, bool]] = []  # (dosya, önceden vardı mı)
    try:
        log("Güncelleme indiriliyor...")
        resp = requests.get(zip_url, timeout=60)
        resp.raise_for_status()
        archive = zipfile.ZipFile(io.BytesIO(resp.content))
        names = [n for n in archive.namelist() if not n.endswith("/")]
        if not names:
            return False, "İndirilen paket boş."
        root = names[0].split("/", 1)[0] + "/"
        files = {n[len(root):]: n for n in names if n.startswith(root) and n[len(root):]}
        if "main.py" not in files or "version.txt" not in files:
            return False, "İndirilen paket geçersiz görünüyor, güncelleme iptal edildi."

        old_requirements = (target / "requirements.txt").read_bytes() if (target / "requirements.txt").exists() else b""

        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        backup_dir.mkdir(parents=True, exist_ok=True)

        log("Dosyalar uygulanıyor...")
        for rel, member in files.items():
            if _is_protected(rel):
                continue
            dest = target / rel
            existed = dest.exists()
            if existed:
                bak = backup_dir / rel
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, bak)
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = archive.read(member)
            if existed and dest.read_bytes() == data:
                continue
            dest.write_bytes(data)
            changed.append((dest, existed))

        new_requirements = (target / "requirements.txt").read_bytes() if (target / "requirements.txt").exists() else b""
        if new_requirements != old_requirements:
            venv_python = target / "venv" / "Scripts" / "python.exe"
            python = str(venv_python) if venv_python.exists() else sys.executable
            log("Yeni paketler kuruluyor...")
            result = subprocess.run(
                [python, "-m", "pip", "install", "-r", str(target / "requirements.txt"), "-q"],
                capture_output=True, text=True, timeout=900,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode != 0:
                raise RuntimeError("Paketler kurulamadı: " + (result.stderr or result.stdout)[-300:])

        shutil.rmtree(backup_dir, ignore_errors=True)
        return True, f"{len(changed)} dosya güncellendi. Sürüm: {local_version(target)}"
    except Exception as exc:
        # Geri al
        for dest, existed in changed:
            try:
                if existed:
                    shutil.copy2(backup_dir / dest.relative_to(target), dest)
                else:
                    dest.unlink(missing_ok=True)
            except Exception:
                pass
        shutil.rmtree(backup_dir, ignore_errors=True)
        return False, f"Güncelleme başarısız, eski sürüme dönüldü: {exc}"


def restart_app() -> None:
    """Uygulamayı yeni kodla yeniden başlatır."""
    python = sys.executable
    subprocess.Popen([python, str(BASE_DIR / "main.py")], cwd=str(BASE_DIR),
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    os._exit(0)
