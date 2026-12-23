"""Constrained HTTPS source retrieval. No cookies, auth forwarding, or execution."""
from __future__ import annotations

import ipaddress
import socket
import ssl
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from datetime import datetime, timezone

MAX_BYTES = 1_000_000
MAX_REDIRECTS = 3
TIMEOUT = 8


class ResearchFetchError(ValueError):
    pass


def _resolve_public(host: str, port: int = 443) -> list[str]:
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise ResearchFetchError("DNS resolution failed") from None
    addresses = sorted({row[4][0] for row in records})
    if not addresses:
        raise ResearchFetchError("No DNS addresses")
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise ResearchFetchError("Private, loopback, link-local, or reserved address blocked")
    return addresses


class TextExtractor(HTMLParser):
    BLOCKED = {"script", "style", "noscript", "svg", "iframe", "form", "nav", "footer", "header"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.parts = []
        self.capture_date = None
        self._date_meta = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in self.BLOCKED:
            self.depth += 1
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            if key in {"article:published_time", "datepublished", "pubdate", "date"}:
                self.capture_date = attrs.get("content")

    def handle_endtag(self, tag):
        if tag in self.BLOCKED and self.depth:
            self.depth -= 1
        if tag in {"p", "li", "h1", "h2", "h3", "article", "section"} and self.parts:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.depth and data.strip():
            self.parts.append(data.strip())


def _fetch_once(url: str, timeout: int = TIMEOUT, max_bytes: int = MAX_BYTES):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ResearchFetchError("Only credential-free HTTPS URLs are allowed")
    if parsed.port not in (None, 443):
        raise ResearchFetchError("Nonstandard HTTPS ports are blocked")
    host = parsed.hostname.encode("idna").decode("ascii")
    # Resolve once, validate every answer, then connect directly to that numeric
    # address. Never pass the hostname to a second resolver or honor env proxies.
    addresses = _resolve_public(host)
    context = ssl.create_default_context()
    last_error = None
    for address in addresses:
        sock = None
        try:
            sock = socket.socket(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect((address, 443, 0, 0) if ":" in address else (address, 443))
            sock.settimeout(timeout)
            tls = context.wrap_socket(sock, server_hostname=host)
            sock = None
            path = parsed.path or "/"
            if parsed.query:
                path += "?" + parsed.query
            request = f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: DemonsEyeResearch/1.0\r\nAccept: text/html,text/plain;q=0.9\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n"
            tls.sendall(request.encode("ascii"))
            stream = tls.makefile("rb")
            status_line = stream.readline(4096).decode("iso-8859-1").strip()
            try:
                status = int(status_line.split(" ", 2)[1])
            except (ValueError, IndexError):
                raise ResearchFetchError("Malformed HTTP status")
            headers = {}
            while True:
                line = stream.readline(8192)
                if line in (b"\r\n", b"\n", b""):
                    break
                if len(line) > 8192 or b":" not in line:
                    raise ResearchFetchError("Malformed response headers")
                key, value = line.decode("iso-8859-1").split(":", 1)
                headers[key.strip().lower()] = value.strip()
            if headers.get("transfer-encoding", "").lower() not in {"", "identity"}:
                raise ResearchFetchError("Transfer-encoded responses are rejected")
            if headers.get("content-encoding", "identity").lower() not in {"", "identity"}:
                raise ResearchFetchError("Compressed response rejected")
            content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
            location = headers.get("location")
            if status in {301, 302, 303, 307, 308} and location:
                return {"redirect": urljoin(url, location)}
            if status != 200:
                raise ResearchFetchError(f"HTTP status {status}")
            if content_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
                raise ResearchFetchError("Unsupported content type")
            length = headers.get("content-length")
            if length:
                try:
                    if int(length) < 0 or int(length) > max_bytes:
                        raise ResearchFetchError("Response exceeds size limit")
                except ValueError:
                    raise ResearchFetchError("Malformed content length") from None
            body = stream.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise ResearchFetchError("Response exceeds size limit")
            charset = "utf-8"
            for item in headers.get("content-type", "").split(";")[1:]:
                if item.strip().lower().startswith("charset="):
                    charset = item.split("=", 1)[1].strip(' "\'')[:40]
            return {"body": body.decode(charset, errors="replace"), "content_type": content_type, "url": url}
        except ResearchFetchError:
            raise
        except Exception as exc:
            last_error = type(exc).__name__
        finally:
            if sock:
                sock.close()
            try:
                tls.close()
            except (UnboundLocalError, AttributeError):
                pass
    raise ResearchFetchError(f"HTTPS retrieval failed ({last_error or 'connection error'})")


def fetch_page(url: str, *, timeout: int = TIMEOUT, max_bytes: int = MAX_BYTES, max_redirects: int = MAX_REDIRECTS) -> dict:
    current = url
    for _ in range(max_redirects + 1):
        result = _fetch_once(current, timeout=max(2, min(timeout, 15)), max_bytes=max(1024, min(max_bytes, MAX_BYTES)))
        if "redirect" not in result:
            body = result["body"]
            if result["content_type"] == "text/html":
                parser = TextExtractor()
                parser.feed(body)
                text = " ".join(" ".join(parser.parts).split())[:25000]
                published = parser.capture_date
            else:
                text, published = " ".join(body.split())[:25000], None
            return {"url": result["url"], "content_type": result["content_type"], "text": text, "publication_date": published, "retrieved_at": datetime.now(timezone.utc).isoformat()}
        redirected = urlsplit(result["redirect"])
        if result["redirect"] == current or redirected.scheme != "https" or not redirected.hostname or redirected.username or redirected.password:
            raise ResearchFetchError("Unsafe or repeated redirect")
        current = result["redirect"]
    raise ResearchFetchError("Too many redirects")


def evidence_confidence(source_quality: list[float], has_primary_data: bool = False) -> dict:
    if not source_quality:
        return {"score": 0, "label": "low", "rationale": "No verified source pages or primary customer evidence."}
    values = [max(0.0, min(1.0, float(x))) for x in source_quality]
    score = round(100 * (sum(values) / len(values)) * (1.0 if has_primary_data else 0.7))
    return {"score": score, "label": "high" if score >= 75 else "medium" if score >= 45 else "low", "rationale": "Source reliability indicator only; web sources do not prove customer demand."}