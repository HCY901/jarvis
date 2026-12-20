#!/usr/bin/env python3
"""
JARVIS — Gercek zamanli sesli yardimci cekirdegi
Haşim Can Yılmaz tarafından yapılmıştır
Windows icin calisma akisi
"""

import asyncio
import datetime
import sys
import threading
import traceback
import os
import re
from pathlib import Path

# Windows konsolunda Türkçe/emoji çıktısı çökmesin; yüksek DPI ekranlarda net görünsün.
from platform_utils import IS_WIN, setup_console_encoding, enable_dpi_awareness, tr_date
setup_console_encoding()
enable_dpi_awareness()

import sounddevice as sd  # type: ignore[reportMissingImports]
from google import genai  # type: ignore[reportMissingImports]
from google.genai import types  # type: ignore[reportMissingImports]

from app_config import get_app_config_value
from ui import JarvisUI
try:
    from memory import long_term
except Exception:  # eksik/bozuk dosya programı çökertmesin
    class long_term:  # type: ignore
        SESSION_ID = ""
        log_turn = staticmethod(lambda *a, **k: None)
        start_background_summary = staticmethod(lambda *a, **k: None)
        recent_context = staticmethod(lambda *a, **k: "")
        recall = staticmethod(lambda *a, **k: "Uzun süreli hafıza dosyası eksik; programı güncelle.")
        clear_history = staticmethod(lambda *a, **k: "Hafıza modülü yüklenemedi.")
from actions.windows_tools import windows_control, start_alarm_loop
from memory.memory_manager import (
    load_memory, update_memory, delete_memory, format_memory_for_prompt, get_user_name, set_user_name,
)
from actions.open_app import open_app
from actions.sys_info  import sys_info
from actions.calendar import get_calendar_events, add_calendar_event, delete_calendar_event
from actions.reminders import get_reminders, add_reminder
from actions.browser   import browser_control
from actions.shell     import shell_run
from actions.whatsapp  import send_whatsapp_message, save_whatsapp_contact
from actions.media     import play_media
from actions.weather   import get_weather_summary
from actions.screen_vision import analyze_screen
from actions.youtube_stats import get_youtube_channel_report
from actions.files import file_control
from actions.software import install_program
from actions import software as _software
from actions.web import web_research
from actions.computer import computer_control
from actions.diagnostics import diagnose_system, set_microphone
from actions.mail import send_email, read_emails, configure_email

# ── Paths ───────────────────────────────────────────────────────────────────
BASE_DIR        = Path(__file__).resolve().parent
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"


CONTROL_TOKEN_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

# ── Model ───────────────────────────────────────────────────────────────────
LIVE_MODEL = "models/gemini-2.5-flash-native-audio-latest"

# ── Audio ───────────────────────────────────────────────────────────────────
CHANNELS         = 1
SEND_SAMPLE_RATE = 16000
RECV_SAMPLE_RATE = 24000
CHUNK_SIZE       = 1024


VIRTUAL_MIC_WORDS = (
    "sonar", "voicemeeter", "vb-audio", "cable", "stereo mix", "stereo kar", "eşleştirici", "eslestirici",
    "mapper", "loopback", "steam streaming", "virtual", "sanal", "birincil ses yakalama", "primary sound capture",
)


def _is_virtual_mic(name: str) -> bool:
    low = (name or "").lower()
    return any(word in low for word in VIRTUAL_MIC_WORDS)


def _preferred_mic_name() -> str:
    return str(get_app_config_value("mic_device", "") or "").strip().lower()


def _input_candidates() -> list:
    """Denenecek mikrofonlar: seçilen > varsayılan (gerçekse) > diğer gerçek cihazlar > sanal cihazlar."""
    try:
        devices = sd.query_devices()
    except Exception:
        return [None]
    try:
        default_in = sd.default.device[0]
    except Exception:
        default_in = None

    inputs = [(i, d["name"]) for i, d in enumerate(devices) if d["max_input_channels"] > 0]
    preferred = _preferred_mic_name()
    ordered, seen = [], set()

    def add(idx, name):
        key = name.lower()[:24]
        if idx not in [o for o in ordered] and key not in seen:
            ordered.append(idx)
            seen.add(key)

    if preferred:
        for i, name in inputs:
            if preferred in name.lower():
                add(i, name)
    names = dict(inputs)
    if default_in in names and not _is_virtual_mic(names[default_in]):
        add(default_in, names[default_in])
    for i, name in inputs:
        if not _is_virtual_mic(name):
            add(i, name)
    for i, name in inputs:
        add(i, name)
    return ordered or [None]


def _open_input_stream(device=None):
    stream = sd.RawInputStream(
        samplerate=SEND_SAMPLE_RATE, channels=CHANNELS, dtype="int16",
        blocksize=CHUNK_SIZE, device=device)
    stream.start()
    return stream


def _device_name(device) -> str:
    try:
        return sd.query_devices(device if device is not None else sd.default.device[0])["name"]
    except Exception:
        return "bilinmeyen cihaz"


def _peak(data: bytes) -> int:
    import array
    samples = array.array("h")
    samples.frombytes(data[: len(data) // 2 * 2])
    return max((abs(x) for x in samples), default=0)


def _open_output_stream():
    stream = sd.RawOutputStream(
        samplerate=RECV_SAMPLE_RATE, channels=CHANNELS, dtype="int16")
    stream.start()
    return stream

# ── Tool tanımları ──────────────────────────────────────────────────────────
TOOL_DECLARATIONS = [
    {
        "name": "open_app",
        "description": "Bilgisayardaki herhangi bir uygulamayı açar. Spotify, Chrome, Edge, Terminal, Dosya Gezgini, VS Code, Hesap Makinesi vb.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app_name": {
                    "type": "STRING",
                    "description": "Uygulama adı (örn. 'Spotify', 'Chrome', 'Terminal')"
                }
            },
            "required": ["app_name"]
        }
    },
    {
        "name": "sys_info",
        "description": "Sistem bilgisi alır: pil durumu, CPU, RAM, disk, saat, tarih, ağ bağlantısı.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "battery | cpu | ram | disk | time | date | network | all"
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "get_weather",
        "description": (
            "Anlik hava durumunu ozetler. Varsayilan konum Istanbul'dur. "
            "Kullanici hava durumunu, sicakligi veya yagmur durumunu sordugunda kullan."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "location": {
                    "type": "STRING",
                    "description": "Sehir veya konum. Bos birakilirsa Istanbul kullanilir."
                }
            }
        }
    },
    {
        "name": "get_calendar_events",
        "description": (
            "Takvimi okur. "
            "Bugun, yarin, siradaki etkinlik veya yaklasan ajandayi ozetler. "
            "Kullanici toplanti, takvim, ajanda, etkinlik veya gunluk programini sordugunda kullan."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "today | tomorrow | next | agenda | week veya dogal dilde "
                        "'onumuzdeki 30 gun', '2 hafta', 'bu ay', 'gelecek ay'"
                    )
                },
                "limit": {
                    "type": "NUMBER",
                    "description": "Maksimum etkinlik sayisi"
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "add_calendar_event",
        "description": (
            "Takvime yeni etkinlik ekler. "
            "Kullanici toplanti, randevu, takvime ekleme veya etkinlik olusturma isterse kullan. "
            "Baslangic tarihini gercek tarih/saat olarak ver; bitis verilmezse varsayilan sure kullanilir."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "title": {
                    "type": "STRING",
                    "description": "Etkinlik basligi. Ornek: 'Disci Randevusu'"
                },
                "start_iso": {
                    "type": "STRING",
                    "description": "Baslangic tarih/saat. ISO veya yyyy-MM-dd HH:mm formatinda."
                },
                "end_iso": {
                    "type": "STRING",
                    "description": "Bitis tarih/saat. Opsiyonel."
                },
                "location": {
                    "type": "STRING",
                    "description": "Etkinlik konumu. Opsiyonel."
                },
                "notes": {
                    "type": "STRING",
                    "description": "Etkinlik notlari. Opsiyonel."
                },
                "calendar_name": {
                    "type": "STRING",
                    "description": "Eklenecek takvim adi. Opsiyonel."
                },
                "all_day": {
                    "type": "BOOLEAN",
                    "description": "true ise tum gun etkinligi olusturur."
                }
            },
            "required": ["title", "start_iso"]
        }
    },
    {
        "name": "delete_calendar_event",
        "description": (
            "Takvimden etkinlik siler. "
            "Kullanici bir toplantiyi, randevuyu veya takvim kaydini silmek istediginde kullan. "
            "Ayni ada birden fazla etkinlik varsa dogru kaydi bulmak icin baslangic tarihini gercek tarih/saat olarak ver."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "title": {
                    "type": "STRING",
                    "description": "Silinecek etkinlik basligi. Ornek: 'Disci Randevusu'"
                },
                "start_iso": {
                    "type": "STRING",
                    "description": "Opsiyonel tarih/saat. Ayni isimli birden fazla etkinligi ayirt etmek icin kullan."
                },
                "calendar_name": {
                    "type": "STRING",
                    "description": "Opsiyonel takvim adi"
                },
                "delete_all_matches": {
                    "type": "BOOLEAN",
                    "description": "true ise eslesen tum etkinlikleri siler"
                }
            },
            "required": ["title"]
        }
    },
    {
        "name": "get_reminders",
        "description": (
            "Animsaticilar listesini okur. "
            "Bugunku, yaklasan, geciken veya tum acik animsaticilari ozetler. "
            "Kullanici hatirlatma, animsatici, reminder veya yapilacaklar listesini sordugunda kullan."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "today | upcoming | overdue | all | next"
                },
                "limit": {
                    "type": "NUMBER",
                    "description": "Maksimum animsatici sayisi"
                },
                "list_name": {
                    "type": "STRING",
                    "description": "Istenirse belirli bir animsatici listesi adi"
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "add_reminder",
        "description": (
            "Yeni bir animsatici ekler. "
            "Kullanici 'hatirlat', 'animsatici ekle', 'reminder kur' dediginde kullan. "
            "Goreli zaman ifadelerini bugunku tarih baglamina gore due_iso alanina ISO formatinda cevir."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "title": {
                    "type": "STRING",
                    "description": "Animsatici basligi"
                },
                "due_iso": {
                    "type": "STRING",
                    "description": "Opsiyonel tarih/saat. Ornek: 2026-04-13T09:00 veya tum gun icin 2026-04-13"
                },
                "notes": {
                    "type": "STRING",
                    "description": "Opsiyonel not"
                },
                "list_name": {
                    "type": "STRING",
                    "description": "Opsiyonel animsatici listesi"
                },
                "priority": {
                    "type": "STRING",
                    "description": "low | medium | high"
                },
                "all_day": {
                    "type": "BOOLEAN",
                    "description": "Tum gun animsatici ise true"
                }
            },
            "required": ["title"]
        }
    },
    {
        "name": "browser_control",
        "description": "Tarayıcıda URL açar, Google'da arama yapar veya YouTube'da ilk sonucu doğrudan oynatır.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "open_url | search | play_youtube"},
                "url":    {"type": "STRING", "description": "Açılacak URL (open_url için)"},
                "query":  {"type": "STRING", "description": "Arama sorgusu (search veya play_youtube için)"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "shell_run",
        "description": (
            "Windows PowerShell komutu çalıştırır; kısıtlama yoktur. Sistemde yapılabilecek HER şey için kullan: "
            "dosya/klasör işlemleri, süreçleri listeleme/sonlandırma (Get-Process, Stop-Process), ağ, kayıt defteri, "
            "servisler, ayarlar, pip/npm/winget, indirme (Invoke-WebRequest), betik yazıp çalıştırma. "
            "Yönetici yetkisi gerekiyorsa as_admin=true (kullanıcı UAC penceresine Evet der). "
            "Uzun süren komutlar için timeout değerini artır."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "command": {"type": "STRING", "description": "Çalıştırılacak PowerShell komutu"},
                "timeout": {"type": "NUMBER", "description": "Saniye cinsinden zaman aşımı (varsayılan 60, en çok 900)"},
                "as_admin": {"type": "BOOLEAN", "description": "true ise yönetici olarak çalıştırır"}
            },
            "required": ["command"]
        }
    },
    {
        "name": "file_control",
        "description": (
            "Dosya ve klasör yönetimi: listele, ara, oku, yaz, ekle, klasör oluştur, kopyala, taşı, SİL, aç. "
            "Silme varsayılan olarak Geri Dönüşüm Kutusu'na gönderir; kullanıcı 'kalıcı sil' derse permanent=true. "
            "Yollarda 'masaüstü', 'belgelerim', 'indirilenler', 'resimler', 'müzik', 'videolar' kullanılabilir "
            "(örn. 'masaüstü/rapor.txt')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "list | search | read | write | append | mkdir | copy | move | delete | open | reveal | info"},
                "path": {"type": "STRING", "description": "Hedef dosya/klasör yolu"},
                "destination": {"type": "STRING", "description": "copy/move için hedef yol"},
                "content": {"type": "STRING", "description": "write/append için içerik"},
                "pattern": {"type": "STRING", "description": "search için dosya adı deseni, örn. '*.pdf' veya 'fatura'"},
                "permanent": {"type": "BOOLEAN", "description": "delete için true ise Geri Dönüşüm Kutusu'nu atlar"},
                "limit": {"type": "NUMBER", "description": "En çok kaç sonuç (varsayılan 40)"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "install_program",
        "description": (
            "Program kurar, kaldırır, günceller veya arar (winget). Kullanıcı 'şunu yükle/kur' dediğinde "
            "action=install ve name=program adı ver. winget'te yoksa action=download_and_run ile resmi indirme "
            "adresini (url) indirip çalıştır. Kurulum arka planda sürer, bitince haber verilir."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "install | uninstall | upgrade | search | list | download | download_and_run"},
                "name": {"type": "STRING", "description": "Program adı, örn. 'VLC', 'Discord', 'Visual Studio Code'"},
                "package_id": {"type": "STRING", "description": "Biliniyorsa winget paket kimliği, örn. 'VideoLAN.VLC'"},
                "url": {"type": "STRING", "description": "download / download_and_run için adres"},
                "wait": {"type": "BOOLEAN", "description": "true ise bitene kadar bekler"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "web_research",
        "description": (
            "İnternette araştırma yapar: arar, en iyi sayfaları okur ve içeriği getirir; sen bunu özetleyip yanıtlarsın. "
            "Güncel bilgi, haber, fiyat, 'şunu araştır', 'internetten bak' isteklerinde kullan. "
            "Belirli bir sayfayı okumak için url ver. Kullanıcı tarayıcıda da görmek isterse open_browser=true."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {"type": "STRING", "description": "Araştırılacak konu / arama ifadesi"},
                "url": {"type": "STRING", "description": "Doğrudan okunacak sayfa adresi (opsiyonel)"},
                "depth": {"type": "NUMBER", "description": "Okunacak sayfa sayısı 1-5 (varsayılan 3)"},
                "open_browser": {"type": "BOOLEAN", "description": "true ise sonucu tarayıcıda da açar"}
            }
        }
    },
    {
        "name": "computer_control",
        "description": (
            "Bilgisayarı doğrudan kontrol eder: metin yazma, tuş/kısayol, fare tıklama, pencere öne getirme, "
            "ekran görüntüsü, ses seviyesi, medya tuşları, ekranı kilitle, uyku, kapat, yeniden başlat. "
            "Ekrandaki bir şeye tıklamadan önce analyze_screen ile ekranı oku, koordinat ve metinleri öğren."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "type_text | press | hotkey | click | double_click | right_click | move | drag_to | scroll | screen_size | mouse_position | wait | focus_window | active_window | list_windows | screenshot | volume_up | volume_down | volume_mute | media_play_pause | media_next | media_prev | lock | sleep | shutdown | restart | cancel_shutdown | sign_out"},
                "text": {"type": "STRING", "description": "type_text için yazılacak metin; focus_window için pencere başlığı"},
                "keys": {"type": "STRING", "description": "press/hotkey için tuşlar, örn. 'ctrl+c', 'win+d', 'enter', 'alt+f4'"},
                "x": {"type": "NUMBER", "description": "Fare X koordinatı"},
                "y": {"type": "NUMBER", "description": "Fare Y koordinatı"},
                "button": {"type": "STRING", "description": "left | right | middle"},
                "clicks": {"type": "NUMBER", "description": "Tıklama sayısı"},
                "amount": {"type": "NUMBER", "description": "scroll miktarı (+yukarı/-aşağı) veya ses adım sayısı"},
                "seconds": {"type": "NUMBER", "description": "wait süresi; shutdown/restart için gecikme (saniye)"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "diagnose_system",
        "description": (
            "Bilgisayarın ve JARVIS'in kendi sorunlarını teşhis eder: mikrofon (izinler, cihazlar, ses seviyesi testi), "
            "hoparlör, internet ve Gemini anahtarı/sürüm durumu. Kullanıcı 'beni duymuyor', 'ses yok', 'mikrofon çalışmıyor', "
            "'neden çalışmıyor', 'ayarlara bak' dediğinde HEMEN bunu çağır, sonucu yorumla ve çözümü söyle. "
            "open_settings=true ile ilgili Windows ayar sayfasını da açar."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "topic": {"type": "STRING", "description": "microphone | speaker | internet | app | all"},
                "open_settings": {"type": "BOOLEAN", "description": "true ise ilgili Windows ayar sayfasını açar"}
            }
        }
    },
    {
        "name": "set_microphone",
        "description": (
            "Kullanılacak mikrofonu değiştirir. diagnose_system çıktısındaki cihaz adının bir parçasını ver "
            "(örn. 'G435', 'Realtek', 'USB'); 'auto' otomatik seçime döner. Sanal cihazlardan (Sonar, Voicemeeter) "
            "ses gelmiyorsa gerçek mikrofonu seç."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {"device": {"type": "STRING", "description": "Mikrofon adı parçası veya 'auto'"}},
            "required": ["device"]
        }
    },
    {
        "name": "send_email",
        "description": (
            "E-posta gönderir (SMTP). Kullanıcı 'mail at/gönder' derse send_now=true. "
            "'Taslak hazırla' derse send_now=false (varsayılan posta uygulamasında taslak açar). "
            "Alıcının adresini bilmiyorsan kullanıcıdan iste. attachment_path ile dosya eklenebilir."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "to": {"type": "STRING", "description": "Alıcı adresi (birden çoksa virgülle)"},
                "subject": {"type": "STRING", "description": "Konu"},
                "body": {"type": "STRING", "description": "Mesaj metni"},
                "cc": {"type": "STRING", "description": "Bilgi (cc) adresleri"},
                "attachment_path": {"type": "STRING", "description": "Eklenecek dosya yolu"},
                "send_now": {"type": "BOOLEAN", "description": "true ise gönderir, false ise taslak açar"}
            },
            "required": ["to"]
        }
    },
    {
        "name": "read_emails",
        "description": "Gelen kutusunu okur. query: unread (okunmamış) | inbox (son gelenler) | gönderen/konu araması.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {"type": "STRING", "description": "unread | inbox | arama metni"},
                "limit": {"type": "NUMBER", "description": "Kaç e-posta (varsayılan 5, en çok 15)"}
            }
        }
    },
    {
        "name": "configure_email",
        "description": (
            "E-posta hesabını ayarlar. Gmail için normal şifre değil 16 haneli uygulama şifresi gerekir. "
            "Kullanıcı 'e-postamı ayarla/bağla' dediğinde adresi ve uygulama şifresini iste."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "address": {"type": "STRING", "description": "E-posta adresi"},
                "app_password": {"type": "STRING", "description": "Uygulama şifresi"}
            },
            "required": ["address", "app_password"]
        }
    },
    {
        "name": "play_media",
        "description": (
            "YouTube veya Spotify üzerinden şarkı, müzik veya video açar. "
            "Kullanıcı belirli bir platform söylerse onu kullan. "
            "Belirtmezse uygun olanı dene. "
            "Kullanıcı 'çal', 'oynat', 'aç' diyorsa autoplay=true kullan."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Şarkı, sanatçı, albüm veya video arama ifadesi"
                },
                "provider": {
                    "type": "STRING",
                    "description": "auto | youtube | spotify"
                },
                "autoplay": {
                    "type": "BOOLEAN",
                    "description": "true ise mümkünse doğrudan oynatır"
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "get_youtube_channel_report",
        "description": (
            "YouTube kanalinin public istatistiklerini ve son videolarin performansini raporlar. "
            "Kullanici kanal istatistiklerini, abone sayisini, son videolarini, buyume hizini "
            "veya YouTube analizini sordugunda kullan. Bu arac Studio yerine public YouTube Data API verisini kullanir."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "Dogal dilde analiz istegi. Ornek: "
                        "'YouTube istatistiklerim nasil', 'son videolarimi analiz et', "
                        "'kanal buyumemi ozetle'"
                    )
                },
                "handle": {
                    "type": "STRING",
                    "description": (
                        "Opsiyonel kanal handle'i, kanal linki veya kanal ID'si. "
                        "Bos birakilirsa ayarlardaki youtube_channel_handle kullanilir."
                    )
                },
                "video_limit": {
                    "type": "NUMBER",
                    "description": "Analize dahil edilecek son video sayisi. Varsayilan 6."
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "analyze_screen",
        "description": (
            "Aktif pencerenin ekran goruntusunu alip Gemini vision ile analiz eder. "
            "Kullanici ekranda ne oldugunu, bir hatayi, gorunen metni, butonlari veya pencere icerigini sordugunda kullan. "
            "Bu surum yalnizca aktif pencereyi destekler."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Kullanicinin ekranla ilgili sorusu. Ornek: 'Bu hatayi oku', 'Ekranda ne var?'"
                },
                "target": {
                    "type": "STRING",
                    "description": "Su an sadece active_window desteklenir."
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "save_memory",
        "description": "Kullanıcı hakkında önemli bilgiyi kalıcı belleğe kaydeder. İsim, tercihler, projeler vb. duyunca sessizce çağır.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": "identity | preferences | projects | notes"
                },
                "key":   {"type": "STRING", "description": "Kısa anahtar (örn. 'name')"},
                "value": {"type": "STRING", "description": "Değer (İngilizce)"}
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "recall_memory",
        "description": "Geçmiş konuşmalarda ve uzun süreli hafızada arama yapar. Kullanıcı 'daha önce ne konuşmuştuk', 'geçen sefer ... demiştim', 'hatırlıyor musun' derse HEMEN çağır; uydurma, sonucu aktar.",
        "parameters": {"type": "OBJECT", "properties": {
            "query": {"type": "STRING", "description": "Aranacak konu/anahtar kelimeler; tüm geçmiş için boş bırak"}}, "required": []}
    },
    {
        "name": "forget_conversations",
        "description": "Kayıtlı tüm konuşma geçmişini ve özetleri siler. Yalnızca kullanıcı açıkça 'konuşma geçmişimi sil' derse çağır.",
        "parameters": {"type": "OBJECT", "properties": {}}
    },
    {
        "name": "windows_control",
        "description": (
            "Windows entegrasyonu. action: clipboard_get (panodaki metni oku), clipboard_set (text'i panoya koy), "
            "notify (title+text ile Windows bildirimi), autostart (value: on/off/boş=durum; Windows ile açılışta başlat), "
            "theme (value: koyu/açık/toggle), brightness (value: 0-100, boş=oku), battery, "
            "windows (açık pencereleri listele), window_minimize/window_maximize/window_restore/window_focus/window_close (title: pencere başlığından parça)."
        ),
        "parameters": {"type": "OBJECT", "properties": {
            "action": {"type": "STRING"}, "text": {"type": "STRING"},
            "title": {"type": "STRING"}, "value": {"type": "STRING"}}, "required": ["action"]}
    },
    {
        "name": "set_user_name",
        "description": "Kullanıcının adını kaydeder; ona bundan sonra bu adla hitap edersin. Ad öğrenince veya değişince çağır.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "name": {"type": "STRING", "description": "Kullanıcının adı, örn. 'Ayşe'"}
            },
            "required": ["name"]
        }
    },
    {
        "name": "delete_memory",
        "description": (
            "Kalici hafizadaki bir kaydi siler. "
            "Kullanici 'bunu hafizandan kaldir', 'unut', 'sil' gibi bir sey derse kullan. "
            "Mumkunse category ve key ile sil; emin degilsen match_text ile ilgili kaydi bulup kaldir."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": "Kaydin kategorisi. Ornek: notes | identity | preferences | projects"
                },
                "key": {
                    "type": "STRING",
                    "description": "Silinecek anahtar. Ornek: claude_limit_refresh"
                },
                "match_text": {
                    "type": "STRING",
                    "description": "Kaydi bulmak icin kullanilacak dogal dil parcasi. Ornek: 'claude ai limit yenilenmesi'"
                }
            }
        }
    },
    {
        "name": "send_whatsapp_message",
        "description": (
            "WhatsApp Desktop veya WhatsApp Web üzerinden mesaj taslağı açar veya mesajı gönderir. "
            "Kişi adı veya telefon numarasıyla çalışabilir. "
            "Telefon numarası verilmemişse kişi adını önce kayıtlı WhatsApp kişileri ve içe aktarılan telefon rehberinde ara. "
            "Kullanıcı 'gönder', 'yolla', 'ile', 'hemen gönder' gibi açık bir gönderme niyeti söylüyorsa "
            "ekstra onay istemeden send_now=true kullan. "
            "Yalnızca 'hazırla', 'taslak aç', 'yaz ama gönderme' diyorsa send_now=false kullan."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "recipient_name": {
                    "type": "STRING",
                    "description": "Kişi adı. Örn: 'Anne', 'Ahmet', 'Ece'"
                },
                "phone_number": {
                    "type": "STRING",
                    "description": "Uluslararası telefon numarası. Örn: +905551112233"
                },
                "message": {
                    "type": "STRING",
                    "description": "Gönderilecek mesaj içeriği"
                },
                "app_target": {
                    "type": "STRING",
                    "description": "desktop | web | auto. Varsayılan auto, tercihen desktop."
                },
                "send_now": {
                    "type": "BOOLEAN",
                    "description": "true ise sohbet açıldıktan sonra mesajı otomatik gönderir"
                }
            },
            "required": ["message"]
        }
    },
    {
        "name": "save_whatsapp_contact",
        "description": (
            "Sık kullanılan bir WhatsApp kişisini adı ve telefon numarasıyla kalıcı belleğe kaydeder. "
            "Kullanıcı bir kişiyi 'annem', 'Ahmet', 'iş ortağım' gibi tekrar kullanılacak şekilde tanımladığında kullan."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "display_name": {
                    "type": "STRING",
                    "description": "Kaydedilecek kişi adı. Örn: 'Annem', 'Ahmet'"
                },
                "phone_number": {
                    "type": "STRING",
                    "description": "Uluslararası telefon numarası. Örn: +905551112233"
                },
                "aliases": {
                    "type": "STRING",
                    "description": "Virgülle ayrılmış alternatif hitaplar. Örn: 'anne, annem, mom'"
                }
            },
            "required": ["display_name", "phone_number"]
        }
    }
]


def get_api_key() -> str:
    return str(get_app_config_value("gemini_api_key", "") or "")


def load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "Sen JARVIS'sin — Windows'ta çalışan kişisel AI asistanı. "
            "Türkçe konuş. Kısa ve net yanıtlar ver. "
            "Araçları kullanarak görevleri tamamla, asla taklit etme."
        )


class JarvisLive:
    def __init__(self, ui: JarvisUI):
        self.ui             = ui
        self.session        = None
        self.audio_in_queue = None
        self.out_queue      = None
        self._loop          = None
        self._is_speaking   = False
        self._speaking_lock = threading.Lock()

        self.ui.on_text_command  = self._on_text_command
        self.ui.on_pause_toggle  = self._on_pause_toggle
        self.ui.on_effects_state_change = self._on_effects_state_change
        self._paused             = False
        _software.notify = self._on_background_result
        long_term.start_background_summary(str(get_app_config_value("gemini_api_key", "") or "").strip())
        start_alarm_loop(self._on_background_result)

    def _on_pause_toggle(self, paused: bool):
        self._paused = paused

    def _on_effects_state_change(self, enabled: bool):
        pass

    def _on_background_result(self, message: str):
        """Arka plan işi (örn. program kurulumu) bitince günlüğe yazar ve JARVIS'e söyletir."""
        self.ui.write_log(f"SYS: {message}")
        if self._loop and self.session:
            asyncio.run_coroutine_threadsafe(
                self.session.send_client_content(
                    turns={"parts": [{"text": f"[SİSTEM BİLDİRİMİ] {message} Bunu kullanıcıya kısaca söyle."}]},
                    turn_complete=True,
                ),
                self._loop,
            )

    def _focus_ui_section_for_tool(self, tool_name: str, args: dict):
        if tool_name == "sys_info":
            query = str(args.get("query", "")).strip().lower()
            if query in {"time", "saat", "zaman", "date", "tarih"}:
                self.ui.focus_panel("time", duration_ms=5200)
            else:
                self.ui.focus_panel("system", duration_ms=5200)
        elif tool_name == "get_weather":
            self.ui.focus_panel("weather", duration_ms=5600)

    def _on_text_command(self, text: str):
        if self._paused:
            return
        self.ui.write_log(f"Siz: {text}")
        if not self._loop or not self.session:
            self.ui.write_log("ERR: JARVIS bağlantısı henüz hazır değil.")
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    async def _interrupt_audio(self):
        try:
            if self.audio_in_queue:
                while not self.audio_in_queue.empty():
                    try:
                        self.audio_in_queue.get_nowait()
                    except Exception:
                        break
            if self.session:
                await self.session.send_realtime_input(audio_stream_end=True)
            self.set_speaking(False)
        except Exception:
            pass


    def set_speaking(self, value: bool):
        with self._speaking_lock:
            self._is_speaking = value
        if value:
            self.ui.set_state("SPEAKING")
        else:
            self.ui.set_state("LISTENING")

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        self.ui.write_debug(f"{tool_name}: {short}", level="ERROR")
        self.ui.set_state("ERROR")

    @staticmethod
    def _result_looks_like_error(result) -> bool:
        text = str(result or "").strip().lower()
        if not text:
            return False
        error_markers = (
            "hata",
            "error",
            "alinamadi",
            "alınamadı",
            "bulunamadi",
            "bulunamadı",
            "acilamadi",
            "açılamadı",
            "tamamlanamadi",
            "tamamlanamadı",
            "gecersiz",
            "geçersiz",
            "izin gerekiyor",
            "izin gerekli",
            "baglanti",
            "bağlantı",
            "gerekli.",
        )
        return any(marker in text for marker in error_markers)

    @staticmethod
    def _should_play_success_sfx(tool_name: str, args: dict, result) -> bool:
        action_tools = {
            "open_app",
            "add_calendar_event",
            "add_reminder",
            "delete_calendar_event",
            "remove_calendar_event",
            "send_email",
            "file_control",
            "install_program",
        }
        if tool_name in action_tools:
            return True

        if tool_name == "send_whatsapp_message":
            text = str(result or "").lower()
            if bool(args.get("send_now", False)):
                return "gönderildi" in text or "gonderildi" in text
            return False

        return False

    @staticmethod
    def _clean_transcript_text(text: str) -> tuple[str, bool]:
        raw = str(text or "")
        had_noise = False
        if CONTROL_TOKEN_RE.search(raw):
            had_noise = True
            raw = CONTROL_TOKEN_RE.sub(" ", raw)
        cleaned = []
        for ch in raw:
            if ch in "\n\r\t" or ord(ch) >= 32:
                cleaned.append(ch)
            else:
                had_noise = True
        normalized = " ".join("".join(cleaned).split())
        return normalized.strip(), had_noise

    def _build_config(self) -> types.LiveConnectConfig:
        memory  = load_memory()
        mem_str = format_memory_for_prompt(memory)
        sys_p   = load_system_prompt()
        now     = datetime.datetime.now()
        time_ctx = f"[ŞU ANKİ ZAMAN]\n{tr_date(now, with_day=True)} — {now.strftime('%H:%M')}\n\n"

        user_name = get_user_name(memory)
        if user_name:
            user_ctx = f"[KULLANICI]\nAdı: {user_name}. Ona sadece adıyla hitap et; 'Bey' veya 'Hanım' ekleme, cinsiyet varsayma.\n\n"
        else:
            user_ctx = (
                "[KULLANICI]\nKullanıcının adını henüz bilmiyorsun. İlk konuşmada kendini kısaca tanıt ve "
                "adını sor; adı söyleyince set_user_name aracını çağır ve ona adıyla hitap etmeye başla. "
                "Kullanıcı adını sonradan değiştirmek isterse yine set_user_name kullan.\n\n"
            )

        parts = [time_ctx, user_ctx]
        if mem_str:
            parts.append(mem_str + "\n\n")
        try:
            past = long_term.recent_context()
            if past:
                parts.append(past + "\n\n")
        except Exception:
            pass
        parts.append(sys_p)

        extra = {}
        if getattr(self, "_use_safety_settings", True):
            # Gemini içerik filtresi eşiklerini en düşüğe çek (resmi API ayarı)
            extra["safety_settings"] = [
                types.SafetySetting(category=cat, threshold="BLOCK_NONE")
                for cat in ("HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
                            "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")
            ]

        return types.LiveConnectConfig(
            **extra,
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": TOOL_DECLARATIONS}],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=str(get_app_config_value("voice", "Charon") or "Charon")
                    )
                )
            ),
        )

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})
        print(f"[JARVIS] 🔧 {name} {args}")
        self.ui.set_state("THINKING")

        loop   = asyncio.get_event_loop()
        result = "Tamam."
        had_exception = False

        try:
            if name == "save_memory":
                cat = args.get("category", "notes")
                key = args.get("key", "")
                val = args.get("value", "")
                if key and val:
                    update_memory({cat: {key: {"value": val}}})
                    print(f"[Memory] 💾 {cat}/{key} = {val}")
                result = "ok"

            elif name == "recall_memory":
                result = await loop.run_in_executor(None, lambda: long_term.recall(args.get("query", "")))

            elif name == "forget_conversations":
                result = long_term.clear_history()

            elif name == "windows_control":
                result = await loop.run_in_executor(None, lambda: windows_control(
                    args.get("action", ""), args.get("text", ""), args.get("title", ""), str(args.get("value", ""))))

            elif name == "set_user_name":
                result = set_user_name(args.get("name", ""))

            elif name == "delete_memory":
                result = delete_memory(
                    args.get("category", ""),
                    args.get("key", ""),
                    args.get("match_text", ""),
                )

            elif name == "open_app":
                r = await loop.run_in_executor(
                    None, lambda: open_app(args.get("app_name", "")))
                result = r or f"{args.get('app_name')} açıldı."

            elif name == "sys_info":
                self._focus_ui_section_for_tool(name, args)
                r = await loop.run_in_executor(
                    None, lambda: sys_info(args.get("query", "all")))
                result = r or "Bilgi alındı."

            elif name == "get_weather":
                self._focus_ui_section_for_tool(name, args)
                r = await loop.run_in_executor(
                    None, lambda: get_weather_summary(args.get("location") or None))
                result = r or "Hava durumu bilgisi alindi."

            elif name == "get_calendar_events":
                r = await loop.run_in_executor(
                    None,
                    lambda: get_calendar_events(
                        args.get("query", "today"),
                        int(args.get("limit", 6) or 6),
                    ),
                )
                result = r or "Takvim bilgisi alindi."

            elif name == "add_calendar_event":
                r = await loop.run_in_executor(
                    None,
                    lambda: add_calendar_event(
                        args.get("title", ""),
                        args.get("start_iso", ""),
                        args.get("end_iso", ""),
                        args.get("notes", ""),
                        args.get("location", ""),
                        args.get("calendar_name", ""),
                        bool(args.get("all_day", False)),
                    ),
                )
                result = r or "Takvim etkinligi eklendi."

            elif name == "delete_calendar_event":
                r = await loop.run_in_executor(
                    None,
                    lambda: delete_calendar_event(
                        args.get("title", ""),
                        args.get("start_iso", ""),
                        args.get("calendar_name", ""),
                        bool(args.get("delete_all_matches", False)),
                    ),
                )
                result = r or "Takvim etkinligi silindi."

            elif name == "get_reminders":
                r = await loop.run_in_executor(
                    None,
                    lambda: get_reminders(
                        args.get("query", "upcoming"),
                        int(args.get("limit", 8) or 8),
                        args.get("list_name", ""),
                    ),
                )
                result = r or "Animsatici bilgisi alindi."

            elif name == "add_reminder":
                r = await loop.run_in_executor(
                    None,
                    lambda: add_reminder(
                        args.get("title", ""),
                        args.get("due_iso", ""),
                        args.get("notes", ""),
                        args.get("list_name", ""),
                        args.get("priority", ""),
                        bool(args.get("all_day", False)),
                    ),
                )
                result = r or "Animsatici eklendi."

            elif name == "browser_control":
                r = await loop.run_in_executor(
                    None, lambda: browser_control(
                        args.get("action"),
                        args.get("url"),
                        args.get("query")
                    ))
                result = r or "Tamam."

            elif name == "shell_run":
                r = await loop.run_in_executor(
                    None, lambda: shell_run(
                        args.get("command", ""),
                        int(args.get("timeout", 60) or 60),
                        bool(args.get("as_admin", False)),
                    ))
                result = r or "Komut çalıştırıldı."

            elif name == "file_control":
                r = await loop.run_in_executor(
                    None, lambda: file_control(
                        args.get("action", ""), args.get("path", ""), args.get("destination", ""),
                        args.get("content", ""), args.get("pattern", ""),
                        bool(args.get("permanent", False)), int(args.get("limit", 40) or 40)))
                result = r or "Tamam."

            elif name == "install_program":
                r = await loop.run_in_executor(
                    None, lambda: install_program(
                        args.get("action", "install"), args.get("name", ""), args.get("package_id", ""),
                        args.get("url", ""), bool(args.get("wait", False))))
                result = r or "Tamam."

            elif name == "web_research":
                r = await loop.run_in_executor(
                    None, lambda: web_research(
                        args.get("query", ""), args.get("url", ""),
                        int(args.get("depth", 3) or 3), bool(args.get("open_browser", False))))
                result = r or "Sonuç bulunamadı."

            elif name == "computer_control":
                r = await loop.run_in_executor(
                    None, lambda: computer_control(
                        args.get("action", ""), args.get("text", ""), args.get("keys", ""),
                        int(args.get("x", 0) or 0), int(args.get("y", 0) or 0),
                        args.get("button", "left") or "left", int(args.get("clicks", 1) or 1),
                        int(args.get("amount", 3) or 3), float(args.get("seconds", 1) or 1)))
                result = r or "Tamam."

            elif name == "diagnose_system":
                r = await loop.run_in_executor(
                    None, lambda: diagnose_system(
                        args.get("topic", "all"), bool(args.get("open_settings", False))))
                result = r or "Teşhis tamamlandı."

            elif name == "set_microphone":
                r = await loop.run_in_executor(None, lambda: set_microphone(args.get("device", "auto")))
                result = r or "Tamam."

            elif name == "send_email":
                r = await loop.run_in_executor(
                    None, lambda: send_email(
                        args.get("to", ""), args.get("subject", ""), args.get("body", ""),
                        args.get("cc", ""), args.get("attachment_path", ""),
                        bool(args.get("send_now", True))))
                result = r or "E-posta işlemi tamamlandı."

            elif name == "read_emails":
                r = await loop.run_in_executor(
                    None, lambda: read_emails(args.get("query", "unread"), int(args.get("limit", 5) or 5)))
                result = r or "E-posta bulunamadı."

            elif name == "configure_email":
                r = await loop.run_in_executor(
                    None, lambda: configure_email(args.get("address", ""), args.get("app_password", "")))
                result = r or "Tamam."

            elif name == "play_media":
                r = await loop.run_in_executor(
                    None,
                    lambda: play_media(
                        args.get("query", ""),
                        args.get("provider", "auto"),
                        bool(args.get("autoplay", True)),
                    ),
                )
                result = r or "Medya oynatma başlatıldı."

            elif name == "get_youtube_channel_report":
                r = await loop.run_in_executor(
                    None,
                    lambda: get_youtube_channel_report(
                        args.get("query", "overview"),
                        args.get("handle", ""),
                        int(args.get("video_limit", 6) or 6),
                    ),
                )
                result = r or "YouTube kanal raporu alindi."

            elif name == "analyze_screen":
                r = await loop.run_in_executor(
                    None,
                    lambda: analyze_screen(
                        args.get("query", "Ekranda ne var?"),
                        args.get("target", "active_window"),
                    ),
                )
                result = r or "Ekran analizi tamamlandi."

            elif name == "send_whatsapp_message":
                r = await loop.run_in_executor(
                    None,
                    lambda: send_whatsapp_message(
                        args.get("message", ""),
                        args.get("phone_number", ""),
                        args.get("recipient_name", ""),
                        bool(args.get("send_now", False)),
                        args.get("app_target", "auto"),
                    ),
                )
                result = r or "WhatsApp işlemi tamamlandı."

            elif name == "save_whatsapp_contact":
                r = await loop.run_in_executor(
                    None,
                    lambda: save_whatsapp_contact(
                        args.get("display_name", ""),
                        args.get("phone_number", ""),
                        args.get("aliases", ""),
                    ),
                )
                result = r or "WhatsApp kişisi kaydedildi."

            else:
                result = f"Bilinmeyen araç: {name}"

        except Exception as e:
            result = f"Hata: {e}"
            had_exception = True
            traceback.print_exc()
            self.speak_error(name, e)

        tool_failed = self._result_looks_like_error(result)
        if tool_failed:
            if not had_exception:
                self.ui.set_state("ERROR")
        elif self._should_play_success_sfx(name, args, result):
            self.ui.play_success_sfx()

        if not tool_failed and not self.ui.muted:
            self.ui.set_state("LISTENING")

        print(f"[JARVIS] 📤 {name} → {str(result)[:80]}")
        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": result}
        )

    async def _send_realtime(self):
        while True:
            msg = await self.out_queue.get()
            await self.session.send_realtime_input(media=msg)

    async def _pump_mic(self, stream, device, can_switch: bool, preferred: str) -> str:
        """Mikrofonu okuyup gönderir. 'dead' (ses yok, sonraki cihaza geç) veya 'changed' (cihaz seçimi değişti) döner."""
        loop = asyncio.get_event_loop()
        started = loop.time()
        loudest, any_signal, warned = 0, False, False
        last_cfg_check = started
        while True:
            try:
                raw, _overflow = await asyncio.to_thread(stream.read, CHUNK_SIZE)
            except Exception as exc:
                self.ui.write_debug(f"Mikrofon okunamadı ({exc})", level="WARN")
                return "error"
            data = bytes(raw)
            now = loop.time()

            if not warned:
                peak = _peak(data)
                loudest = max(loudest, peak)
                any_signal = any_signal or peak > 0
                if loudest >= 200:
                    warned = True  # ses geliyor, sorun yok
                elif not any_signal and now - started > 4 and can_switch:
                    return "dead"
                elif now - started > 12:
                    warned = True
                    self.ui.write_log(
                        "ERR: Mikrofondan ses gelmiyor. Windows'ta Ayarlar > Ses > Giriş bölümünden doğru "
                        "mikrofonu seç, sesini kontrol et ve Gizlilik > Mikrofon iznini aç. "
                        "JARVIS'e 'mikrofonumu kontrol et' diyebilirsin."
                    )

            if now - last_cfg_check > 3:
                last_cfg_check = now
                if _preferred_mic_name() != preferred:
                    return "changed"

            with self._speaking_lock:
                jarvis_speaking = self._is_speaking
            if not jarvis_speaking and not self.ui.muted and not self._paused:
                await self.out_queue.put({"data": data, "mime_type": "audio/pcm"})

    async def _listen_audio(self):
        """Mikrofon sorunları oturumu ASLA düşürmez: cihazlar sırayla denenir, hiçbiri olmazsa yazılı sohbet sürer."""
        print("[JARVIS] 🎤 Mikrofon başladı")
        failures_logged = 0
        while True:
            preferred = _preferred_mic_name()
            candidates = _input_candidates()
            silent_devices: list = []
            outcome = ""

            for position, device in enumerate(candidates):
                try:
                    stream = await asyncio.to_thread(_open_input_stream, device)
                except Exception as exc:
                    self.ui.write_debug(f"Mikrofon açılamadı: {_device_name(device)} ({exc})", level="WARN")
                    continue
                self.ui.write_log(f"SYS: Mikrofon: {_device_name(device)}")
                can_switch = position < len(candidates) - 1
                try:
                    outcome = await self._pump_mic(stream, device, can_switch, preferred)
                except Exception as exc:  # beklenmedik hata: bu cihazı atla
                    self.ui.write_debug(f"Mikrofon hatası: {exc}", level="WARN")
                    outcome = "error"
                finally:
                    try:
                        stream.close()
                    except Exception:
                        pass
                if outcome == "changed":
                    break
                if outcome == "dead":
                    silent_devices.append(device)
                    self.ui.write_log(f"SYS: {_device_name(device)} sessiz, başka mikrofon deneniyor...")
                else:
                    self.ui.write_log(f"SYS: {_device_name(device)} çalışmıyor, başka mikrofon deneniyor...")

            if outcome == "changed":
                self.ui.write_log("SYS: Mikrofon seçimi değişti, yeniden başlatılıyor...")
                continue

            if silent_devices:
                # Okunabilen ama sessiz cihazlar var: ilkiyle devam et ve kullanıcıyı uyar
                self.ui.write_log(
                    "ERR: Hiçbir mikrofondan ses gelmiyor. Mikrofon fiziksel olarak kapalı/sessizde olabilir "
                    "ya da Windows izni kapalı. Yazarak 'mikrofonumu kontrol et' de."
                )
                try:
                    stream = await asyncio.to_thread(_open_input_stream, silent_devices[0])
                    try:
                        await self._pump_mic(stream, silent_devices[0], False, preferred)
                    finally:
                        stream.close()
                except Exception as exc:
                    self.ui.write_debug(f"Mikrofon hatası: {exc}", level="WARN")
                continue

            # Hiç çalışan mikrofon yok: oturum açık kalır, yazılı sohbet çalışır; periyodik yeniden dene
            if failures_logged < 2:
                failures_logged += 1
                self.ui.write_log(
                    "ERR: Çalışan bir mikrofon bulunamadı. Yazarak sohbet edebilirsin. Windows'ta mikrofonun bağlı "
                    "olduğunu ve Gizlilik > Mikrofon iznini kontrol et; 'mikrofonumu kontrol et' yazarsan bakarım."
                )
            await asyncio.sleep(20)

    async def _receive_audio(self):
        print("[JARVIS] 👂 Alım başladı")
        out_buf, in_buf = [], []
        output_noise = False
        output_noise_samples = []
        try:
            while True:
                async for response in self.session.receive():
                    if response.data:
                        self.audio_in_queue.put_nowait(response.data)

                    if response.server_content:
                        sc = response.server_content

                        if sc.output_transcription and sc.output_transcription.text:
                            self.set_speaking(True)
                            raw_txt = sc.output_transcription.text.strip()
                            if raw_txt:
                                txt, had_noise = self._clean_transcript_text(raw_txt)
                                if had_noise:
                                    output_noise = True
                                    if len(output_noise_samples) < 4:
                                        output_noise_samples.append(raw_txt)
                                if txt:
                                    out_buf.append(txt)

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = sc.input_transcription.text.strip()
                            if txt:
                                in_buf.append(txt)
                                self.ui.mark_user_activity(True)

                        if sc.turn_complete:
                            self.set_speaking(False)

                            full_in = " ".join(in_buf).strip()
                            if full_in:
                                long_term.log_turn("user", full_in)
                                self.ui.write_log(f"Siz: {full_in}")
                            in_buf = []

                            full_out = " ".join(out_buf).strip()
                            if full_out:
                                long_term.log_turn("assistant", full_out)
                                self.ui.write_log(f"JARVIS: {full_out}")
                                if output_noise_samples:
                                    self.ui.write_debug(
                                        "Kısmen filtrelenen ses transcripti: " + " | ".join(output_noise_samples),
                                        level="WARN",
                                    )
                            elif output_noise:
                                self.ui.write_log("ERR: JARVIS sesli yanıtını çözümlerken bir hata oluştu.")
                                if output_noise_samples:
                                    self.ui.write_debug(
                                        "Filtrelenen ham transcript: " + " | ".join(output_noise_samples),
                                        level="WARN",
                                    )
                                self.ui.set_state("ERROR")
                            out_buf = []
                            output_noise = False
                            output_noise_samples = []

                    if response.tool_call:
                        fn_responses = []
                        for fc in response.tool_call.function_calls:
                            print(f"[JARVIS] 📞 {fc.name}")
                            fr = await self._execute_tool(fc)
                            fn_responses.append(fr)
                        await self.session.send_tool_response(
                            function_responses=fn_responses)

        except Exception as e:
            print(f"[JARVIS] ❌ Alım: {e}")
            traceback.print_exc()
            raise

    async def _play_audio(self):
        print("[JARVIS] 🔊 Ses çalma başladı")
        stream = await asyncio.to_thread(_open_output_stream)
        try:
            while True:
                chunk = await self.audio_in_queue.get()
                self.set_speaking(True)
                await asyncio.to_thread(stream.write, chunk)
        except Exception as e:
            print(f"[JARVIS] ❌ Ses: {e}")
            raise
        finally:
            self.set_speaking(False)
            stream.close()

    async def run(self):
        client = genai.Client(
            api_key=get_api_key(),
            http_options={"api_version": "v1alpha"}
        )

        while True:
            # Duraklatılmışsa bağlanma, bekle
            if self._paused:
                await asyncio.sleep(1)
                continue

            try:
                print("[JARVIS] 🔌 Bağlanıyor...")
                self.ui.set_state("THINKING")
                config = self._build_config()

                async with (
                    client.aio.live.connect(model=LIVE_MODEL, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session        = session
                    self._loop          = asyncio.get_event_loop()
                    self.audio_in_queue = asyncio.Queue()
                    self.out_queue      = asyncio.Queue(maxsize=10)

                    print("[JARVIS] ✅ Bağlandı.")
                    self._connect_failures = 0
                    self.ui.set_state("LISTENING")
                    self.ui.write_log("SYS: JARVIS hazır. Dinliyorum...")

                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())

            except Exception as e:
                print(f"[JARVIS] ⚠️ {e}")
                traceback.print_exc()
                self._connect_failures = getattr(self, "_connect_failures", 0) + 1
                if getattr(self, "_use_safety_settings", True) and (
                    "safety" in str(e).lower() or self._connect_failures >= 2
                ):
                    # Model güvenlik ayarını kabul etmiyorsa onsuz yeniden bağlan
                    self._use_safety_settings = False
                    print("[JARVIS] Güvenlik ayarları kapatıldı, yeniden deneniyor.")
                self.set_speaking(False)
                self.ui.write_log(f"ERR: JARVIS baglantisi kesildi veya internete ulasilamiyor — {e}")
                self.ui.set_state("ERROR")
                print("[JARVIS] 🔄 3 saniyede yeniden bağlanıyor...")
                await asyncio.sleep(3)


def main():
    if os.environ.get("TERM_PROGRAM") == "vscode":
        print("[JARVIS] VS Code icinden baslatildi.")

    ui = JarvisUI()

    def runner():
        ui.wait_for_api_key()
        jarvis = JarvisLive(ui)
        try:
            asyncio.run(jarvis.run())
        except KeyboardInterrupt:
            print("\n🔴 Kapatılıyor...")

    threading.Thread(target=runner, daemon=True).start()
    ui.root.mainloop()


if __name__ == "__main__":
    main()
