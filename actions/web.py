"""
Web araştırması — arama yapar, sayfaları okur ve özetlenmek üzere metni döndürür.
Haşim Can Yılmaz tarafından yapılmıştır
"""

from __future__ import annotations

import base64
import html
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

import requests

from platform_utils import open_url

_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
}


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "aside", "iframe"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self.parts: list[str] = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            text = data.strip()
            if len(text) > 2:
                self.parts.append(text)


def fetch_page_text(url: str, limit: int = 2500) -> tuple[str, str]:
    resp = requests.get(url, headers=_HEADERS, timeout=10)
    resp.raise_for_status()
    if "html" not in resp.headers.get("content-type", "html"):
        return "", f"[{resp.headers.get('content-type')} içerik]"
    resp.encoding = resp.encoding if resp.encoding and resp.encoding.lower() != "iso-8859-1" else resp.apparent_encoding
    parser = _TextExtractor()
    parser.feed(resp.text)
    text = re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
    return parser.title.strip(), text[:limit]


def _clean(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment or "")).strip()


def _decode_bing_url(href: str) -> str:
    """Bing yönlendirme adresinden (…/ck/a?…&u=a1<base64>) gerçek adresi çıkarır."""
    href = html.unescape(href)
    if "bing.com/ck/a" not in href:
        return href
    query = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
    token = (query.get("u") or [""])[0]
    if token.startswith("a1"):
        raw = token[2:]
        raw += "=" * (-len(raw) % 4)
        try:
            return base64.urlsafe_b64decode(raw).decode("utf-8")
        except Exception:
            return href
    return href


def _search_bing(query: str, count: int) -> list[dict]:
    resp = requests.get("https://www.bing.com/search", params={"q": query, "setlang": "tr"},
                        headers=_HEADERS, timeout=12)
    resp.raise_for_status()
    results = []
    for block in re.findall(r'<li class="b_algo".*?</li>', resp.text, re.S):
        m = re.search(r'<h2[^>]*><a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        url = _decode_bing_url(m.group(1))
        if not url.startswith("http"):
            continue
        sn = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        results.append({"url": url, "title": _clean(m.group(2)), "snippet": _clean(sn.group(1)) if sn else ""})
        if len(results) >= count:
            break
    return results


def _search(query: str, count: int) -> list[dict]:
    return _search_bing(query, count)


def web_research(query: str = "", url: str = "", depth: int = 3, open_browser: bool = False) -> str:
    """query verilirse arar ve ilk `depth` sayfayı okur; url verilirse yalnızca o sayfayı okur."""
    if url:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        try:
            title, text = fetch_page_text(url, 5000)
        except Exception as exc:
            return f"Sayfa okunamadı: {exc}"
        if open_browser:
            open_url(url)
        return f"{title or url}\n{text}"

    query = (query or "").strip()
    if not query:
        return "Araştırılacak konu belirtilmedi."
    depth = max(1, min(5, int(depth or 3)))

    if open_browser:
        open_url("https://www.google.com/search?q=" + urllib.parse.quote(query))

    try:
        results = _search(query, max(depth, 5))
    except Exception as exc:
        return f"Arama yapılamadı: {exc}"
    if not results:
        return f"'{query}' için sonuç bulunamadı."

    def grab(item):
        try:
            _, text = fetch_page_text(item["url"], 1800)
            return text
        except Exception:
            return ""

    with ThreadPoolExecutor(max_workers=depth) as pool:
        pages = list(pool.map(grab, results[:depth]))

    lines = [f"'{query}' araştırması — {len(results)} sonuç:"]
    for i, item in enumerate(results[:depth]):
        lines.append(f"\n[{i + 1}] {item['title']}\n{item['url']}\n{item['snippet']}")
        if pages[i]:
            lines.append("İçerik: " + pages[i])
    for item in results[depth:]:
        lines.append(f"\n- {item['title']} — {item['url']}")
    return "\n".join(lines)
