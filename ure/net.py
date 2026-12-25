"""All outbound HTTP. Provider APIs go through get_json; arbitrary pages go through fetch_document,
which refuses private addresses, follows redirects by hand, respects robots.txt and caps the size."""
import hashlib
import ipaddress
import json
import socket
import threading
import time
from dataclasses import dataclass
from xml.etree import ElementTree
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests

from . import textutil

MAX_HTML = 3 * 1024 * 1024
MAX_PDF = 10 * 1024 * 1024
MAX_TEXT_CHARS = 80_000
MIN_READABLE = 400


class ProviderError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class _FeedTreeBuilder(ElementTree.TreeBuilder):
    def doctype(self, name, pubid, system):
        # Reject XML declarations of document types, but allow HTML examples in CDATA.
        raise ProviderError("unsupported feed format")


@dataclass
class FetchResult:
    ok: bool
    reason: str = ""
    status: int = 0
    kind: str = ""
    text: str = ""
    final_url: str = ""
    title: str = ""
    published: str = ""


@dataclass
class _Raw:
    ok: bool
    reason: str = ""
    status: int = 0
    ctype: str = ""
    body: bytes = b""
    final_url: str = ""
    truncated: bool = False


class Fetcher:
    def __init__(self, settings, db=None, session=None):
        self.s = settings
        self.db = db
        self.session = session or requests.Session()
        try:
            self.session.headers.update({"User-Agent": settings.user_agent, "Accept-Language": "en"})
        except AttributeError:
            pass
        self._robots = {}
        self._lock = threading.Lock()
        self._last = {}
        self._limited_until = {}

    # provider APIs
    def get_json(self, url, params=None, ttl=86400, *, headers=None, attempts=3, interval=0, body=None):
        # Never forward authentication headers to a redirect target.
        key = hashlib.sha256((url + json.dumps([params or {}, body], sort_keys=True)).encode()).hexdigest()
        if self.db is not None and ttl > 0:
            cached = self.db.cache_get(key, ttl)
            if cached:
                return json.loads(cached)
        host = urlparse(url).hostname
        last = None
        for attempt in range(attempts):
            self._check_limit(host)
            self._pace(host, interval)
            # A concurrent request may have been throttled while this one waited.
            self._check_limit(host)
            try:
                method = self.session.post if body is not None else self.session.get
                r = method(url, params=params, timeout=self.s.http_timeout, allow_redirects=False,
                           headers={"Accept": "application/json", **(headers or {})},
                           **({"json": body} if body is not None else {}))
            except requests.RequestException as e:
                last = ProviderError(f"{type(e).__name__}")
            else:
                if r.status_code == 200:
                    try:
                        data = r.json()
                    except ValueError:
                        raise ProviderError("the response was not valid JSON", 200)
                    if self.db is not None and ttl > 0:
                        self.db.cache_put(key, json.dumps(data))
                    return data
                if r.status_code == 429:
                    retry = r.headers.get("Retry-After", "")
                    seconds = max(1, int(retry)) if retry.isdecimal() and len(retry) <= 8 else 60
                    with self._lock:
                        self._limited_until[host] = max(self._limited_until.get(host, 0), time.monotonic() + seconds)
                    raise ProviderError("HTTP 429", 429)
                if r.status_code in (500, 502, 503, 504):
                    last = ProviderError(f"HTTP {r.status_code}", r.status_code)
                else:
                    raise ProviderError(f"HTTP {r.status_code}", r.status_code)
            if attempt + 1 < attempts and self.s.backoff:
                time.sleep(min(self.s.backoff * (2 ** attempt), 4))
        raise last or ProviderError("no response")

    def _check_limit(self, host):
        with self._lock:
            if self._limited_until.get(host, 0) > time.monotonic():
                raise ProviderError("temporarily rate limited (HTTP 429)", 429)

    def get_calendar(self, url):
        key = "calendar:" + url
        cached = self.db.cache_get(key, 3600) if self.db else None
        if cached:
            return cached
        raw = self._guarded_get(url, MAX_HTML)
        if not raw.ok or raw.truncated:
            raise ProviderError(raw.reason or "calendar too large", raw.status)
        html = raw.body.decode("utf-8", "replace")
        if self.db:
            self.db.cache_put(key, html)
        return html

    def get_feed(self, url, ttl=300):
        """Fetch a fixed public RSS endpoint. Filter it locally, without sending the question."""
        key = "feed:" + url
        cached = self.db.cache_get(key, ttl) if self.db else None
        if cached:
            return json.loads(cached)
        raw = self._guarded_get(url, 1024 * 1024, accept="application/rss+xml,application/atom+xml,application/xml,text/xml")
        if not raw.ok or raw.truncated:
            raise ProviderError(raw.reason or "feed too large", raw.status)
        xml = raw.body.decode("utf-8-sig", "replace")
        try:
            root = ElementTree.fromstring(xml, parser=ElementTree.XMLParser(target=_FeedTreeBuilder()))
            channel = root.find("channel")
        except ElementTree.ParseError as exc:
            raise ProviderError("invalid news feed") from exc
        if root.tag == "{http://www.w3.org/2005/Atom}feed":
            items = []
            for entry in root.findall("{*}entry")[:200]:
                link = next((x.get("href") for x in entry.findall("{*}link")
                             if x.get("rel", "alternate") == "alternate" and x.get("href")), "")
                items.append({"title": entry.findtext("{*}title") or "", "link": link,
                              "description": (entry.findtext("{*}summary") or entry.findtext("{*}content") or "")[:1500],
                              "pubDate": entry.findtext("{*}published") or entry.findtext("{*}updated") or ""})
        elif channel is not None:
            items = [{key: item.findtext(key) or "" for key in ("title", "link", "description", "pubDate")}
                     for item in channel.findall("item")[:200]]
        else:
            raise ProviderError("missing feed channel")
        if self.db:
            self.db.cache_put(key, json.dumps(items))
        return items

    # arbitrary pages
    @staticmethod
    def _public(host):
        try:
            infos = socket.getaddrinfo(host, None)
        except (socket.gaierror, UnicodeError):
            return False
        for info in infos:
            try:
                ip = ipaddress.ip_address(info[4][0].split("%")[0])
            except ValueError:
                return False
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            if not ip.is_global:
                return False
        return True

    def _pace(self, host, interval=0):
        interval = max(interval, self.s.pace_seconds)
        if not interval:
            return
        with self._lock:
            now = time.monotonic()
            wait = self._last.get(host, 0) + interval - now
            self._last[host] = max(now, self._last.get(host, 0) + interval)
        if wait > 0:
            time.sleep(wait)

    def _guarded_get(self, url, max_bytes, check_robots=True, accept="text/html,application/pdf;q=0.9,*/*;q=0.1"):
        current, hops = url, 0
        while True:
            try:
                p = urlparse(current)
                port = p.port
            except ValueError:
                return _Raw(False, "the address is invalid")
            if p.scheme not in ("http", "https") or not p.hostname or p.username is not None or "\\" in p.netloc:
                return _Raw(False, "the address is not a web page")
            if port is not None and port not in (80, 443):
                return _Raw(False, "the address uses an unusual port")
            if not self._public(p.hostname):
                return _Raw(False, "the address does not resolve to a public server")
            if check_robots:
                allowed, why = self._robots_ok(current)
                if not allowed:
                    return _Raw(False, why)
            self._pace(p.hostname)
            try:
                r = self.session.get(
                    current, timeout=self.s.http_timeout, stream=True, allow_redirects=False, headers={"Accept": accept}
                )
            except requests.RequestException as e:
                return _Raw(False, f"the request failed ({type(e).__name__})")
            status = r.status_code
            if status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                nxt = urljoin(current, r.headers["Location"])
                r.close()
                hops += 1
                if hops > 4:
                    return _Raw(False, "too many redirects")
                current = nxt
                continue
            if status in (401, 402, 403):
                r.close()
                return _Raw(False, f"access is restricted (HTTP {status})", status, final_url=current)
            if status in (404, 410):
                r.close()
                return _Raw(False, "the page no longer exists", status, final_url=current)
            if status >= 400:
                r.close()
                return _Raw(False, f"the server answered HTTP {status}", status, final_url=current)
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            chunks, total, truncated = [], 0, False
            try:
                for chunk in r.iter_content(65536):
                    total += len(chunk)
                    if total > max_bytes:
                        truncated = True
                        break
                    chunks.append(chunk)
            except requests.RequestException as e:
                r.close()
                return _Raw(False, f"the download failed ({type(e).__name__})", status, final_url=current)
            r.close()
            return _Raw(True, "", status, ctype, b"".join(chunks), current, truncated)

    def _robots_ok(self, url):
        p = urlparse(url)
        origin = f"{p.scheme}://{p.netloc}"
        with self._lock:
            entry = self._robots.get(origin)
        if entry is None or time.time() - entry[2] > 3600:
            raw = self._guarded_get(origin + "/robots.txt", 512 * 1024, check_robots=False, accept="text/plain,*/*;q=0.1")
            if raw.ok and raw.status == 200:
                rp = RobotFileParser()
                rp.parse(raw.body.decode("utf-8", "replace").splitlines())
                entry = ("rules", rp, time.time())
            elif 400 <= raw.status < 500:
                entry = ("open", None, time.time())
            else:
                entry = ("unreadable", None, time.time())
            with self._lock:
                self._robots[origin] = entry
        mode, rp, _ = entry
        if mode == "open":
            return True, ""
        if mode == "unreadable":
            return False, "the site's robots.txt could not be read, so it was not fetched"
        if rp.can_fetch("U-R-E", url) and rp.can_fetch("*", url):
            return True, ""
        return False, "the site's robots.txt does not allow automated access"

    def fetch_document(self, url):
        raw = self._guarded_get(url, MAX_PDF)
        if not raw.ok:
            return FetchResult(False, raw.reason, raw.status, final_url=raw.final_url)
        ctype = raw.ctype
        body = raw.body
        metadata = {}
        if ctype == "application/pdf" or body[:5] == b"%PDF-":
            if raw.truncated:
                return FetchResult(False, "the PDF is too large to read", raw.status, final_url=raw.final_url)
            try:
                text = textutil.pdf_to_text(body)
            except RuntimeError as e:
                return FetchResult(False, str(e), raw.status, final_url=raw.final_url)
            kind, title = "pdf", ""
            paras = [t.strip() for t in text.split("\n") if len(t.strip()) >= 60]
        elif ctype in ("text/html", "application/xhtml+xml", "") or ctype.startswith("text/html"):
            if len(body) > MAX_HTML:
                body = body[:MAX_HTML]
            title, paras = textutil.html_to_paragraphs(body, metadata)
            kind = "html"
        elif ctype == "text/plain":
            text = body[:MAX_HTML].decode("utf-8", "replace")
            kind, title = "text", ""
            paras = [t.strip() for t in text.split("\n\n") if len(t.strip()) >= 60]
        else:
            return FetchResult(False, f"unsupported content type ({ctype})", raw.status, final_url=raw.final_url)
        text = "\n".join(paras)[:MAX_TEXT_CHARS]
        if len(text) < MIN_READABLE or textutil.readable_ratio(text) < 0.7:
            return FetchResult(False, "the page has no readable text", raw.status, final_url=raw.final_url)
        return FetchResult(True, "", raw.status, kind, text, raw.final_url, title, metadata.get("published", ""))
