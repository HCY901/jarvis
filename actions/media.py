"""
Medya oynatma — YouTube ve Spotify Desktop (Windows).
Haşim Can Yılmaz tarafından yapılmıştır
"""

from __future__ import annotations

import os
import time
import urllib.parse

from actions.browser import browser_control
from platform_utils import open_target, powershell, send_keys, wait_for_foreground


def _spotify_installed() -> bool:
    appdata = os.environ.get("APPDATA", "")
    if appdata and os.path.exists(os.path.join(appdata, "Spotify", "Spotify.exe")):
        return True
    ok, out = powershell(
        "Get-StartApps | Where-Object { $_.Name -eq 'Spotify' } | Select-Object -First 1 -ExpandProperty Name",
        timeout=15,
    )
    return ok and "spotify" in out.lower()


def _play_youtube(query: str) -> str:
    return browser_control("play_youtube", query=query)


def _play_spotify(query: str, autoplay: bool = True) -> str:
    if not _spotify_installed():
        return "Spotify yüklü görünmüyor."

    try:
        open_target(f"spotify:search:{urllib.parse.quote(query.strip())}")
    except Exception as exc:
        return f"Spotify açılamadı: {exc}"

    if not autoplay:
        return f"Spotify içinde '{query}' araması açıldı."

    # En iyi çaba: Spotify öne gelince ilk sonucu seçip oynat
    if not wait_for_foreground("spotify", timeout=10):
        return f"Spotify araması açıldı ama otomatik oynatma yapılamadı (pencere öne gelmedi): {query}"
    time.sleep(2.2)
    for key, wait in (("tab", 0.25), ("down", 0.25), ("enter", 0.6), ("space", 0.0)):
        send_keys(key)
        time.sleep(wait)
    return f"Spotify'da oynatılıyor: {query}"


def play_media(query: str, provider: str = "auto", autoplay: bool = True) -> str:
    if not query or not query.strip():
        return "Çalınacak içerik belirtilmedi."

    provider = (provider or "auto").strip().lower()
    if provider == "spotify":
        result = _play_spotify(query, autoplay=autoplay)
        if "yüklü görünmüyor" in result:
            return result + " YouTube'dan açmamı ister misin?"
        return result
    # youtube / auto / diger: tarayicida dogrudan oynatma en guvenilir yoldur
    return _play_youtube(query)
