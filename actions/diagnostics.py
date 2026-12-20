"""
Sistem teşhisi — mikrofon, hoparlör, internet ve JARVIS'in kendi durumu.
Haşim Can Yılmaz tarafından yapılmıştır
"""

from __future__ import annotations

import array
import socket
import subprocess
import time

from app_config import get_app_config_value, save_app_config
from platform_utils import NO_WINDOW, open_target


def _reg_value(path: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return str(winreg.QueryValueEx(key, "Value")[0])
    except Exception:
        return "bilinmiyor"


def _mic_report() -> list[str]:
    lines = ["— MİKROFON —"]
    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    global_access = _reg_value(base)
    desktop_access = _reg_value(base + r"\NonPackaged")
    lines.append(f"Windows mikrofon izni (genel): {global_access}")
    lines.append(f"Masaüstü uygulamalarına izin: {desktop_access}")
    problems = []
    if global_access.lower() == "deny":
        problems.append("Windows'ta mikrofon erişimi tamamen KAPALI.")
    if desktop_access.lower() == "deny":
        problems.append("'Masaüstü uygulamalarının mikrofona erişmesine izin ver' KAPALI — JARVIS bu yüzden duyamaz.")

    try:
        import sounddevice as sd
        devices = sd.query_devices()
        inputs = [(i, d) for i, d in enumerate(devices) if d["max_input_channels"] > 0]
        default_in = sd.default.device[0]
        if not inputs:
            problems.append("Bilgisayarda hiç mikrofon (giriş cihazı) bulunamadı.")
        else:
            lines.append(f"Giriş cihazı sayısı: {len(inputs)}")
            for i, d in inputs[:8]:
                mark = " (varsayılan)" if i == default_in else ""
                lines.append(f"  [{i}] {d['name']}{mark}")
            peaks = []
            try:
                stream = sd.RawInputStream(samplerate=16000, channels=1, dtype="int16", blocksize=1024)
                stream.start()
                end = time.time() + 3
                while time.time() < end:
                    raw, _ = stream.read(1024)
                    samples = array.array("h")
                    samples.frombytes(bytes(raw))
                    peaks.append(max((abs(x) for x in samples), default=0))
                stream.close()
                level = max(peaks) if peaks else 0
                lines.append(f"3 sn ses seviyesi (en yüksek): {level} / 32767")
                if level == 0:
                    problems.append("Mikrofon açılıyor ama hiç ses (sıfır) geliyor: izin kapalı olabilir, cihaz fiziksel olarak kapalı/sessize alınmış olabilir ya da yanlış cihaz seçili.")
                elif level < 150:
                    problems.append("Ses çok düşük: mikrofon sesini artır, doğru cihazı seç veya konuşurken tekrar dene (test sırasında sessiz ortam olabilir).")
                else:
                    lines.append("Mikrofon ses alıyor, donanım tarafı sağlıklı görünüyor.")
            except Exception as exc:
                problems.append(f"Mikrofon açılamadı: {exc}")
    except Exception as exc:
        problems.append(f"Ses kütüphanesi hatası: {exc}")

    lines += (["SORUNLAR:"] + [f"• {p}" for p in problems]) if problems else ["Belirgin bir sorun bulunamadı."]
    return lines


def _speaker_report() -> list[str]:
    lines = ["— HOPARLÖR —"]
    try:
        import sounddevice as sd
        devices = sd.query_devices()
        out_idx = sd.default.device[1]
        outputs = [d for d in devices if d["max_output_channels"] > 0]
        lines.append(f"Çıkış cihazı sayısı: {len(outputs)}")
        if out_idx is not None and out_idx >= 0:
            lines.append(f"Varsayılan çıkış: {devices[out_idx]['name']}")
        else:
            lines.append("SORUN: Varsayılan ses çıkışı yok.")
    except Exception as exc:
        lines.append(f"SORUN: {exc}")
    return lines


def _internet_report() -> list[str]:
    lines = ["— İNTERNET —"]
    for host in ("generativelanguage.googleapis.com", "github.com"):
        try:
            socket.create_connection((host, 443), timeout=5).close()
            lines.append(f"{host}: ulaşılabiliyor")
        except Exception as exc:
            lines.append(f"SORUN: {host} erişilemiyor ({exc})")
    return lines


def _app_report() -> list[str]:
    lines = ["— JARVIS —"]
    key = str(get_app_config_value("gemini_api_key", "") or "").strip()
    lines.append("Gemini API anahtarı: " + ("girili" if key else "SORUN: BOŞ — ayarlardan girilmeli"))
    try:
        import updater
        lines.append(f"Sürüm: {updater.local_version()}")
    except Exception:
        pass
    return lines


def set_microphone(device: str = "auto") -> str:
    """Kullanılacak mikrofonu seçer (ad parçası). 'auto' otomatik seçime döner. Birkaç saniyede uygulanır."""
    device = (device or "auto").strip()
    if device.lower() in ("auto", "otomatik", ""):
        save_app_config({"mic_device": ""})
        return "Mikrofon otomatik seçime döndü; birkaç saniye içinde uygulanır."
    try:
        import sounddevice as sd
        names = [d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0]
    except Exception as exc:
        return f"Cihazlar okunamadı: {exc}"
    matches = [n for n in names if device.lower() in n.lower()]
    if not matches:
        return "Eşleşen mikrofon yok. Mevcutlar: " + "; ".join(dict.fromkeys(names))
    save_app_config({"mic_device": device})
    return f"Mikrofon '{matches[0]}' olarak seçildi; birkaç saniye içinde yeniden bağlanıp kullanır."


SETTINGS_PAGES = {
    "microphone": "ms-settings:privacy-microphone",
    "speaker": "ms-settings:sound",
    "internet": "ms-settings:network-status",
}


def diagnose_system(topic: str = "all", open_settings: bool = False) -> str:
    topic = (topic or "all").strip().lower()
    aliases = {"mikrofon": "microphone", "mic": "microphone", "ses": "speaker", "hoparlör": "speaker",
               "hoparlor": "speaker", "ağ": "internet", "ag": "internet", "program": "app", "jarvis": "app"}
    topic = aliases.get(topic, topic)

    report: list[str] = []
    if topic in ("microphone", "all"):
        report += _mic_report()
    if topic in ("speaker", "all"):
        report += _speaker_report()
    if topic in ("internet", "all"):
        report += _internet_report()
    if topic in ("app", "all"):
        report += _app_report()
    if not report:
        return "Bilinmeyen konu. microphone | speaker | internet | app | all kullan."

    if open_settings:
        page = SETTINGS_PAGES.get(topic if topic != "all" else "microphone")
        if page:
            try:
                open_target(page)
                report.append(f"Windows ayar sayfası açıldı ({page}).")
            except Exception as exc:
                report.append(f"Ayar sayfası açılamadı: {exc}")
    return "\n".join(report)
