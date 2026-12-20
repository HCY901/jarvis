"""
Dosya yönetimi — listeleme, okuma, yazma, kopyalama, taşıma, silme (Geri Dönüşüm Kutusu).
Haşim Can Yılmaz tarafından yapılmıştır
"""

from __future__ import annotations

import ctypes
import fnmatch
import os
import shutil
import subprocess
from ctypes import wintypes
from pathlib import Path

from platform_utils import open_target

# ── Özel klasörler ───────────────────────────────────────────────────────────
_CSIDL = {"desktop": 0x0000, "documents": 0x0005, "music": 0x000D, "videos": 0x000E, "pictures": 0x0027}
_FOLDER_WORDS = {
    "masaüstü": "desktop", "masaustu": "desktop", "desktop": "desktop",
    "belgelerim": "documents", "belgeler": "documents", "documents": "documents", "dökümanlar": "documents",
    "resimler": "pictures", "fotoğraflar": "pictures", "pictures": "pictures",
    "müzik": "music", "muzik": "music", "music": "music",
    "videolar": "videos", "videos": "videos",
    "indirilenler": "downloads", "downloads": "downloads", "indirmeler": "downloads",
}


def special_folder(name: str) -> Path:
    key = _FOLDER_WORDS.get(name.strip().lower())
    home = Path.home()
    if key == "downloads":
        try:
            class GUID(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
            guid = GUID(0x374DE290, 0x123F, 0x4565, (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
            ptr = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(ptr)) == 0:
                path = Path(ptr.value)
                ctypes.windll.ole32.CoTaskMemFree(ptr)
                return path
        except Exception:
            pass
        return home / "Downloads"
    if key:
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, _CSIDL[key], None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
        return home / key.capitalize()
    return home


def resolve_path(raw: str) -> Path:
    """'masaüstü/rapor.txt', '~/x', '%USERPROFILE%\\x' gibi yolları çözer."""
    text = os.path.expandvars((raw or "").strip().strip('"'))
    if not text:
        return Path.cwd()
    first, _, rest = text.replace("\\", "/").partition("/")
    if first.lower() in _FOLDER_WORDS:
        base = special_folder(first)
        return (base / rest) if rest else base
    return Path(text).expanduser()


# ── Koruma: yanlış anlaşılan komutla sistemi silmeyi önler ───────────────────
def _protected(path: Path) -> str | None:
    try:
        p = path.resolve()
    except Exception:
        p = path
    if p == Path(p.anchor):
        return "sürücü kökü"
    home = Path.home().resolve()
    system_roots = [Path(os.environ.get(k, "")).resolve() for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData") if os.environ.get(k)]
    for root in system_roots:
        if p == root:
            return f"sistem klasörü ({root})"
        if root == Path(os.environ.get("SystemRoot", "")).resolve() and root in p.parents:
            return "Windows sistem dosyaları"
    if p == home:
        return "kullanıcı profil klasörü"
    for key in ("desktop", "documents", "downloads", "pictures", "music", "videos"):
        if p == special_folder(key).resolve():
            return f"{key} klasörünün kendisi (içindeki dosyaları belirt)"
    return None


# ── Geri Dönüşüm Kutusu ──────────────────────────────────────────────────────
class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def _send_to_recycle_bin(path: Path) -> bool:
    op = _SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = str(path) + "\0\0"
    op.fFlags = 0x0040 | 0x0010 | 0x0400 | 0x0004  # ALLOWUNDO | NOCONFIRMATION | NOERRORUI | SILENT
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return result == 0 and not op.fAnyOperationsAborted and not path.exists()


def _fmt_size(num: int) -> str:
    size = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{num} B"


def file_control(action: str, path: str = "", destination: str = "", content: str = "",
                 pattern: str = "", permanent: bool = False, limit: int = 40) -> str:
    action = (action or "").strip().lower()
    limit = max(1, min(200, int(limit or 40)))
    target = resolve_path(path)

    try:
        if action == "list":
            if not target.exists():
                return f"Yol bulunamadı: {target}"
            if target.is_file():
                return f"{target} bir dosya ({_fmt_size(target.stat().st_size)})."
            entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
            lines = [f"{target} — {len(entries)} öğe:"]
            for entry in entries[:limit]:
                if entry.is_dir():
                    lines.append(f"[klasör] {entry.name}")
                else:
                    try:
                        lines.append(f"{entry.name} ({_fmt_size(entry.stat().st_size)})")
                    except OSError:
                        lines.append(entry.name)
            if len(entries) > limit:
                lines.append(f"... ve {len(entries) - limit} öğe daha")
            return "\n".join(lines)

        if action == "search":
            root = target if path else special_folder("desktop").parent
            if not root.exists():
                return f"Yol bulunamadı: {root}"
            pat = pattern or "*"
            if not any(ch in pat for ch in "*?["):
                pat = f"*{pat}*"
            found = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in ("AppData", "node_modules", ".git", "$Recycle.Bin", "Windows")]
                for name in filenames + dirnames:
                    if fnmatch.fnmatch(name.lower(), pat.lower()):
                        found.append(os.path.join(dirpath, name))
                        if len(found) >= limit:
                            break
                if len(found) >= limit:
                    break
            if not found:
                return f"'{pattern}' ile eşleşen dosya bulunamadı ({root})."
            return f"{len(found)} sonuç:\n" + "\n".join(found)

        if action == "read":
            if not target.is_file():
                return f"Dosya bulunamadı: {target}"
            data = target.read_bytes()[:200_000]
            for enc in ("utf-8-sig", "cp1254", "latin-1"):
                try:
                    text = data.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            return text[:6000] + ("\n... (kısaltıldı)" if len(text) > 6000 else "")

        if action in ("write", "append"):
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "a" if action == "append" else "w", encoding="utf-8", newline="") as fh:
                fh.write(content or "")
            return f"{'Eklendi' if action == 'append' else 'Yazıldı'}: {target}"

        if action == "mkdir":
            target.mkdir(parents=True, exist_ok=True)
            return f"Klasör hazır: {target}"

        if action in ("copy", "move"):
            if not path or not destination:
                return "Kaynak (path) ve hedef (destination) gerekli."
            if not target.exists():
                return f"Kaynak bulunamadı: {target}"
            dest = resolve_path(destination)
            if dest.is_dir():
                dest = dest / target.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if action == "move":
                reason = _protected(target)
                if reason:
                    return f"Taşıma engellendi: {reason}."
                shutil.move(str(target), str(dest))
                return f"Taşındı: {target} → {dest}"
            if target.is_dir():
                shutil.copytree(target, dest, dirs_exist_ok=True)
            else:
                shutil.copy2(target, dest)
            return f"Kopyalandı: {target} → {dest}"

        if action == "delete":
            if not path:
                return "Silinecek yol belirtilmedi."
            if not target.exists():
                return f"Yol bulunamadı: {target}"
            reason = _protected(target)
            if reason:
                return f"Silme engellendi: {reason}. İçindeki belirli dosyaları söylersen silerim."
            if not permanent:
                if _send_to_recycle_bin(target):
                    return f"Geri Dönüşüm Kutusu'na taşındı: {target}"
                # Kutu kullanılamıyorsa (ağ sürücüsü vb.) kalıcı sil
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink()
            return f"Kalıcı olarak silindi: {target}"

        if action == "open":
            open_target(str(target))
            return f"Açıldı: {target}"

        if action == "reveal":
            subprocess.Popen(["explorer", "/select,", str(target)])
            return f"Dosya Gezgini'nde gösterildi: {target}"

        if action == "info":
            if not target.exists():
                return f"Yol bulunamadı: {target}"
            st = target.stat()
            import datetime as dt
            kind = "klasör" if target.is_dir() else "dosya"
            return f"{target}: {kind}, {_fmt_size(st.st_size)}, değiştirilme {dt.datetime.fromtimestamp(st.st_mtime):%d.%m.%Y %H:%M}"

        return "Bilinmeyen işlem. list | search | read | write | append | mkdir | copy | move | delete | open | reveal | info kullan."
    except PermissionError as exc:
        return f"Erişim reddedildi ({exc}). Yönetici olarak çalıştırmayı dene: shell_run(as_admin=true)."
    except Exception as exc:
        return f"Dosya işlemi başarısız: {exc}"
