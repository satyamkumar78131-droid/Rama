"""Rama — URL reader (SSRF-safe).

User diya hua URL fetch karke title + readable text + links nikalta hai.

Safety (SSRF protection):
- Sirf http/https. localhost, private, loopback, link-local, reserved,
  multicast IPs BLOCK — hostname resolve karke har IP check hoti hai.
- Cloud metadata endpoints (169.254.169.254, metadata.google.internal) block.
- Redirects manually follow hote hain (max 5) — har redirect pe dobara
  wahi IP check, taaki public URL private address pe redirect na kar sake.
- Size limit (1 MB), timeout (10s), sirf text content-types
  (html/plain/json/markdown/xml). Binary download nahi hota.

Note: DNS rebinding (check ke baad IP badal jana) ka chhota risk bachta
hai kyunki connection hostname se banta hai — ye standard approach hai;
poori suraksha ke liye validated IP se direct connect + TLS SNI chahiye
hota jo stdlib se saaf nahi hota.
"""
import html as html_mod
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

MAX_BYTES = 1_000_000       # 1 MB se zyada download nahi
MAX_TEXT_CHARS = 20000      # jawab me itna text max
MAX_LINKS = 50
TIMEOUT = 10
MAX_REDIRECTS = 5

_BLOCKED_HOSTS = {
    "localhost", "metadata.google.internal", "metadata.goog",
    "instance-data", "instance-data-compute",
}
_ALLOWED_TYPES = (
    "text/html", "text/plain", "text/markdown", "application/json",
    "application/xhtml+xml", "text/xml", "application/xml",
    "application/rss+xml", "application/atom+xml", "",
)


class UrlReadError(Exception):
    """User ko dikhane layak saaf error."""


def _ip_is_blocked(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return bool(
        ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_reserved or ip.is_multicast or ip.is_unspecified
        or not ip.is_global
    )


def validate_public_url(url: str, resolver=None) -> str:
    """URL public hai ya nahi check karo. Galat/blocked ho to UrlReadError.
    resolver: test ke liye injectable (hostname -> [ip, ...])."""
    url = (url or "").strip()
    if not url:
        raise UrlReadError("URL khali hai.")
    if "://" not in url:
        url = "https://" + url
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UrlReadError("Sirf http/https URL padh sakta hoon.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise UrlReadError("URL me website ka naam (host) nahi mila.")
    if host in _BLOCKED_HOSTS or host.endswith(".localhost") \
            or host.endswith(".local") or host.endswith(".internal"):
        raise UrlReadError("Ye address private/internal hai — suraksha ke liye block hai.")
    # Host khud IP ho to seedha check
    try:
        ipaddress.ip_address(host)
        if _ip_is_blocked(host):
            raise UrlReadError("Ye IP private/internal hai — suraksha ke liye block hai.")
        return url
    except ValueError:
        pass
    # Hostname resolve karke har IP check karo
    resolve = resolver or _resolve_host
    try:
        ips = resolve(host)
    except Exception:
        raise UrlReadError("Website ka address nahi mila (DNS fail). URL check karo.")
    if not ips:
        raise UrlReadError("Website ka address nahi mila (DNS fail). URL check karo.")
    for ip in ips:
        if _ip_is_blocked(ip):
            raise UrlReadError(
                "Ye website private/internal address pe jaati hai — "
                "suraksha ke liye block hai.")
    return url


def _resolve_host(host: str):
    infos = socket.getaddrinfo(host, None)
    return sorted({info[4][0] for info in infos})


class _TextExtractor(HTMLParser):
    """HTML se title, readable text aur links nikalo (script/style chhodo)."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "form",
                 "nav", "footer", "header", "aside", "button", "select"}

    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.title_parts = []
        self.text_parts = []
        self.links = []
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        if tag == "title":
            self._in_title = True
        if tag in ("p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr"):
            self.text_parts.append("\n")
        if tag == "a" and self._skip_depth == 0:
            href = dict(attrs).get("href") or ""
            href = href.strip()
            if href and not href.startswith(("#", "javascript:", "mailto:", "tel:")):
                absolute = urllib.parse.urljoin(self.base_url, href)
                if absolute.startswith(("http://", "https://")) \
                        and absolute not in self.links \
                        and len(self.links) < MAX_LINKS:
                    self.links.append(absolute)

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
        elif self._skip_depth == 0:
            text = data.strip()
            if text:
                self.text_parts.append(text)


def _extract_html(raw: bytes, base_url: str):
    page = raw.decode("utf-8", "replace")
    parser = _TextExtractor(base_url)
    try:
        parser.feed(page)
    except Exception:
        pass
    title = re.sub(r"\s+", " ", " ".join(parser.title_parts)).strip()
    text = "\n".join(parser.text_parts)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    # Meta description bhi summary ke kaam aati hai
    meta = ""
    m = re.search(
        r'<meta[^>]+(?:name|property)=["\'](?:description|og:description)["\']'
        r'[^>]+content=["\']([^"\']+)["\']', page, flags=re.I)
    if m:
        meta = html_mod.unescape(m.group(1)).strip()
    return title, text, parser.links, meta


def read_url(url: str, resolver=None, opener=None) -> dict:
    """URL padho -> {url, final_url, title, text, links, summary, chars}.
    Blocked/fail ho to UrlReadError (saaf Hinglish message ke saath).
    opener: test ke liye injectable — opener(url) -> (status, headers, bytes)
    ya redirect ke liye headers me 'Location'."""
    current = validate_public_url(url, resolver=resolver)
    original = current

    for _hop in range(MAX_REDIRECTS + 1):
        if opener is not None:
            status, headers, raw = opener(current)
            headers = {str(k).lower(): v for k, v in (headers or {}).items()}
        else:
            status, headers, raw = _fetch_once(current)
        if status in (301, 302, 303, 307, 308):
            location = headers.get("location") or ""
            if not location:
                raise UrlReadError("Website ne redirect diya par naya address nahi diya.")
            nxt = urllib.parse.urljoin(current, location)
            # Redirect target pe bhi poori SSRF check
            current = validate_public_url(nxt, resolver=resolver)
            continue
        if status >= 400:
            raise UrlReadError(f"Website ne error diya (HTTP {status}). "
                               "Page login ke peeche ho sakta hai ya band hai.")
        content_type = (headers.get("content-type") or "").split(";")[0].strip().lower()
        if content_type and not any(content_type.startswith(t) for t in _ALLOWED_TYPES if t):
            raise UrlReadError(
                f"Ye file type ({content_type}) padh nahi sakta — "
                "sirf web page / text / JSON padh sakta hoon.")
        if len(raw) > MAX_BYTES:
            raw = raw[:MAX_BYTES]
        if content_type in ("text/html", "application/xhtml+xml", ""):
            title, text, links, meta = _extract_html(raw, current)
        else:
            title, meta, links = "", "", []
            text = raw.decode("utf-8", "replace").strip()
        if not text and meta:
            text = meta
        summary = meta or (text[:400].strip() + ("…" if len(text) > 400 else ""))
        return {
            "url": original,
            "final_url": current,
            "title": title,
            "text": text[:MAX_TEXT_CHARS],
            "links": links,
            "summary": summary,
            "chars": len(text),
            "truncated": len(text) > MAX_TEXT_CHARS,
        }
    raise UrlReadError("Bahut zyada redirects hue — page nahi khula.")


def _fetch_once(url: str):
    """Ek request, redirect follow KIYE BINA -> (status, headers, bytes)."""

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None  # redirect ko HTTPError banne do, hum khud handle karenge

    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers={
        "User-Agent": "RAMA/1.0 (personal AI assistant; URL reader)",
        "Accept": "text/html,text/plain,application/json;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
    })
    try:
        with opener.open(req, timeout=TIMEOUT) as resp:
            return resp.status, dict(resp.headers.items()), \
                resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        headers = dict(e.headers.items()) if e.headers else {}
        if e.code in (301, 302, 303, 307, 308):
            return e.code, headers, b""
        return e.code, headers, b""
    except Exception as e:
        raise UrlReadError(
            "Page nahi khula — net slow ho sakta hai ya website band hai. "
            f"({type(e).__name__})")
