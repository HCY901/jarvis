"""
TTS (Text-to-Speech) — Windows System.Speech (SAPI). Ek kurulum gerektirmez.
Haşim Can Yılmaz tarafından yapılmıştır
"""

import subprocess
import threading

from platform_utils import NO_WINDOW


def _speak_windows(text: str) -> None:
    safe = text.replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$tr=$s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'tr*' } | Select-Object -First 1;"
        "if($tr){ $s.SelectVoice($tr.VoiceInfo.Name) };"
        f"$s.Speak('{safe}')"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        check=False, creationflags=NO_WINDOW,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def speak_text(text: str, on_done=None, blocking: bool = False):
    """Metni sesli okur. blocking=True ise bitene kadar bekler."""
    if not text or not text.strip():
        if on_done:
            on_done()
        return
    if len(text) > 500:
        text = text[:500] + "..."

    def _run():
        try:
            _speak_windows(text)
        except Exception:
            pass
        if on_done:
            on_done()

    if blocking:
        _run()
    else:
        threading.Thread(target=_run, daemon=True).start()


def get_available_voices() -> list[str]:
    """Sistemdeki mevcut sesleri listeler."""
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() | "
        "ForEach-Object { $_.VoiceInfo.Name }"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, creationflags=NO_WINDOW,
        )
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]
    except Exception:
        return []
