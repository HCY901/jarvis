"""
E-posta — SMTP ile gönderir, IMAP ile okur (Gmail, Outlook.com, Yahoo, iCloud).
Haşim Can Yılmaz tarafından yapılmıştır

Kurulum: config/api_keys.json içine email_address ve email_password (uygulama
şifresi) yazılır — ya da JARVIS'e "e-postamı ayarla" denir (configure_email).
Ayar yoksa varsayılan posta uygulamasında taslak (mailto:) açılır.
"""

from __future__ import annotations

import email
import imaplib
import mimetypes
import os
import re
import smtplib
import ssl
import urllib.parse
from email.header import decode_header, make_header
from email.message import EmailMessage
from pathlib import Path

from app_config import get_app_config_value, save_app_config
from platform_utils import open_target

# domain -> (smtp_host, smtp_port, imap_host)
PROVIDERS = {
    "gmail.com":      ("smtp.gmail.com", 465, "imap.gmail.com"),
    "googlemail.com": ("smtp.gmail.com", 465, "imap.gmail.com"),
    "outlook.com":    ("smtp-mail.outlook.com", 587, "outlook.office365.com"),
    "hotmail.com":    ("smtp-mail.outlook.com", 587, "outlook.office365.com"),
    "live.com":       ("smtp-mail.outlook.com", 587, "outlook.office365.com"),
    "yahoo.com":      ("smtp.mail.yahoo.com", 465, "imap.mail.yahoo.com"),
    "icloud.com":     ("smtp.mail.me.com", 587, "imap.mail.me.com"),
    "me.com":         ("smtp.mail.me.com", 587, "imap.mail.me.com"),
}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _credentials() -> tuple[str, str]:
    address = str(get_app_config_value("email_address", "") or "").strip()
    password = str(get_app_config_value("email_password", "") or "").replace(" ", "")
    return address, password


def _provider(address: str):
    domain = address.rsplit("@", 1)[-1].lower()
    return PROVIDERS.get(domain)


def _split_addresses(raw: str) -> list[str]:
    parts = re.split(r"[;,]", raw or "")
    return [p.strip() for p in parts if p.strip()]


def configure_email(address: str, app_password: str) -> str:
    address = (address or "").strip()
    if not _EMAIL_RE.match(address):
        return "Geçersiz e-posta adresi."
    if not (app_password or "").strip():
        return "Uygulama şifresi gerekli."
    if _provider(address) is None:
        return (
            f"{address.rsplit('@', 1)[-1]} alan adı için hazır ayar yok. "
            "Gmail, Outlook/Hotmail, Yahoo veya iCloud adresi kullan."
        )
    save_app_config({"email_address": address, "email_password": app_password.replace(" ", "")})
    # Bağlantıyı doğrula
    try:
        _imap_connect().logout()
    except Exception as exc:
        return (
            "E-posta bilgileri kaydedildi ama giriş doğrulanamadı: "
            f"{exc}. Gmail için normal şifre değil, 16 haneli 'uygulama şifresi' gerekir "
            "(Google Hesabı > Güvenlik > Uygulama şifreleri)."
        )
    return f"E-posta ayarlandı ve giriş doğrulandı: {address}."


def _imap_connect() -> imaplib.IMAP4_SSL:
    address, password = _credentials()
    provider = _provider(address)
    if not address or not password or provider is None:
        raise RuntimeError("E-posta ayarlı değil")
    conn = imaplib.IMAP4_SSL(provider[2], 993, timeout=20)
    conn.login(address, password)
    return conn


def _mailto(to: str, subject: str, body: str, cc: str) -> str:
    query = {"subject": subject or "", "body": body or ""}
    if cc:
        query["cc"] = cc
    url = "mailto:" + urllib.parse.quote(to or "") + "?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote)
    open_target(url)
    return url


def send_email(to: str, subject: str = "", body: str = "", cc: str = "",
               attachment_path: str = "", send_now: bool = True) -> str:
    recipients = _split_addresses(to)
    cc_list = _split_addresses(cc)
    if not recipients:
        return "Alıcı e-posta adresi gerekli."
    bad = [r for r in recipients + cc_list if not _EMAIL_RE.match(r)]
    if bad:
        return f"Geçersiz e-posta adresi: {', '.join(bad)}"

    address, password = _credentials()
    provider = _provider(address) if address else None

    if not send_now or not address or not password or provider is None:
        try:
            _mailto(", ".join(recipients), subject, body, ", ".join(cc_list))
        except Exception as exc:
            return f"E-posta taslağı açılamadı: {exc}"
        if send_now:
            return (
                "E-posta ayarlı olmadığı için taslak varsayılan posta uygulamasında açıldı; "
                "göndermek için Gönder'e bas. Otomatik gönderim için 'e-postamı ayarla' de "
                "(adres + uygulama şifresi)."
            )
        return f"{', '.join(recipients)} için e-posta taslağı açıldı."

    msg = EmailMessage()
    msg["From"] = address
    msg["To"] = ", ".join(recipients)
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    msg["Subject"] = subject or "(konu yok)"
    msg.set_content(body or "")

    if attachment_path:
        path = Path(os.path.expandvars(attachment_path)).expanduser()
        if not path.is_file():
            return f"Ek dosyası bulunamadı: {path}"
        ctype, _ = mimetypes.guess_type(str(path))
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name)

    host, port, _imap = provider
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=30, context=ssl.create_default_context()) as smtp:
                smtp.login(address, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=30) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                smtp.login(address, password)
                smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        return ("E-posta girişi reddedildi. Gmail için normal şifre değil 'uygulama şifresi' gerekir; "
                "'e-postamı ayarla' ile yeniden gir.")
    except Exception as exc:
        return f"E-posta gönderilemedi: {exc}"
    return f"E-posta gönderildi: {', '.join(recipients)} — {subject or '(konu yok)'}"


def _decode(value) -> str:
    try:
        return str(make_header(decode_header(value or ""))).strip()
    except Exception:
        return str(value or "")


def _preview(msg: email.message.Message, limit: int = 220) -> str:
    text = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and not part.get_filename():
                payload = part.get_payload(decode=True) or b""
                text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
                break
    else:
        payload = msg.get_payload(decode=True) or b""
        text = payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("..." if len(text) > limit else "")


def read_emails(query: str = "unread", limit: int = 5) -> str:
    address, password = _credentials()
    if not address or not password:
        return ("E-posta ayarlı değil. 'e-postamı ayarla' diyip adresini ve uygulama şifreni ver; "
                "ya da config/api_keys.json içine email_address ve email_password yaz.")
    limit = max(1, min(15, int(limit or 5)))
    q = (query or "unread").strip()
    low = q.lower()

    try:
        conn = _imap_connect()
    except Exception as exc:
        return f"E-posta girişi başarısız: {exc}"

    try:
        conn.select("INBOX", readonly=True)
        if low in ("unread", "okunmamis", "okunmamış", "yeni", ""):
            criteria = ["UNSEEN"]
        elif low in ("inbox", "all", "son", "latest", "gelen"):
            criteria = ["ALL"]
        else:
            # Gönderen / konu / metin araması (IMAP UTF-8 için ASCII'ye indirgeme)
            term = q.replace('"', "")
            criteria = ["OR", "FROM", f'"{term}"', "SUBJECT", f'"{term}"']
        try:
            status, data = conn.search(None, *criteria)
        except Exception:
            status, data = conn.search(None, "ALL")
        ids = data[0].split() if status == "OK" and data and data[0] else []
        if not ids:
            return "Eşleşen e-posta yok." if criteria != ["UNSEEN"] else "Okunmamış e-posta yok."
        total = len(ids)
        lines = [f"{total} e-posta bulundu, son {min(limit, total)} tanesi:"]
        for num in reversed(ids[-limit:]):
            status, msg_data = conn.fetch(num, "(BODY.PEEK[])")
            if status != "OK" or not msg_data or not msg_data[0]:
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            sender = _decode(msg.get("From"))
            subject = _decode(msg.get("Subject")) or "(konu yok)"
            date = _decode(msg.get("Date"))[:25]
            lines.append(f"- {sender} | {subject} | {date}\n  {_preview(msg)}")
        return "\n".join(lines)
    except Exception as exc:
        return f"E-postalar okunamadı: {exc}"
    finally:
        try:
            conn.logout()
        except Exception:
            pass
