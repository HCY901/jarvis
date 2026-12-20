"""
Sistem bilgisi — psutil + Windows
Haşim Can Yılmaz tarafından yapılmıştır
"""

import datetime
import os
import re
import socket

from platform_utils import run_hidden, tr_date

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False


def sys_info(query: str) -> str:
    query = query.lower().strip()

    results = []

    if query in ("battery", "pil", "all"):
        results.append(_battery())

    if query in ("cpu", "işlemci", "all"):
        results.append(_cpu())

    if query in ("ram", "bellek", "memory", "all"):
        results.append(_ram())

    if query in ("disk", "depolama", "all"):
        results.append(_disk())

    if query in ("time", "saat", "zaman", "all"):
        now = datetime.datetime.now()
        results.append(f"Saat: {now.strftime('%H:%M:%S')}")

    if query in ("date", "tarih", "all"):
        now = datetime.datetime.now()
        results.append(f"Tarih: {tr_date(now, with_day=True)}")

    if query in ("network", "ağ", "wifi", "all"):
        results.append(_network())

    if not results:
        results.append(f"Bilinmeyen sorgu: {query}. battery/cpu/ram/disk/time/date/network/all kullanın.")

    return "\n".join(r for r in results if r)


def _battery() -> str:
    if HAS_PSUTIL:
        bat = psutil.sensors_battery()
        if bat:
            status = "Şarj oluyor" if bat.power_plugged else "Pilde"
            return f"Pil: %{bat.percent:.0f} — {status}"
        return "Pil bulunamadı (bu bilgisayar masaüstü veya prize bağlı)."
    return "Pil bilgisi alınamadı."


def _cpu() -> str:
    if HAS_PSUTIL:
        usage = psutil.cpu_percent(interval=0.5)
        count = psutil.cpu_count(logical=True)
        freq  = psutil.cpu_freq()
        freq_str = f", {freq.current:.0f} MHz" if freq else ""
        return f"CPU: %{usage:.1f} kullanım — {count} çekirdek{freq_str}"
    return "CPU bilgisi alınamadı."


def _ram() -> str:
    if HAS_PSUTIL:
        vm = psutil.virtual_memory()
        total = vm.total / (1024**3)
        used  = vm.used  / (1024**3)
        pct   = vm.percent
        return f"RAM: {used:.1f}GB / {total:.1f}GB kullanımda (%{pct:.0f})"
    return "RAM bilgisi alınamadı."


def _disk() -> str:
    if HAS_PSUTIL:
        root = os.path.abspath(os.sep)
        du = psutil.disk_usage(root)
        total = du.total / (1024**3)
        used  = du.used  / (1024**3)
        free  = du.free  / (1024**3)
        return f"Disk ({root}): {used:.1f}GB kullanıldı, {free:.1f}GB boş (toplam {total:.1f}GB)"
    return "Disk bilgisi alınamadı."


def _local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1)
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except Exception:
        return ""


def _network() -> str:
    ssid = ""
    try:
        out = run_hidden(["netsh", "wlan", "show", "interfaces"],
                         capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            m = re.match(r"^\s*SSID\s*:\s*(.+)$", line)
            if m and "BSSID" not in line:
                ssid = m.group(1).strip()
                break
    except Exception:
        pass
    ip = _local_ip()
    if ssid:
        return f"WiFi: {ssid} bağlı" + (f" (IP {ip})" if ip else "")
    if ip:
        return f"Ağ: IP {ip}"
    return "Ağ bağlantısı bulunamadı."
