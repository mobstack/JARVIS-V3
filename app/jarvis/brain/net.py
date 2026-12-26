"""Plain HTTPS with the standard library: one warm connection, server-sent events, instant abort."""
from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import subprocess
import threading
import time
import urllib.request
from urllib.parse import urlsplit

from ..log import log

_tls: ssl.SSLContext | None = None


def _context(fresh: bool = False) -> ssl.SSLContext:
    """Full certificate checking against the Windows store."""
    global _tls
    if _tls is None or fresh:
        _tls = ssl.create_default_context()
        _tls.verify_flags &= ~ssl.VERIFY_X509_STRICT            # as browsers do: antivirus certificates often lack optional fields
    return _tls


def ask_windows_to_trust(url: str) -> bool:
    """Windows stores a root certificate only once one of its own programs has needed it, so Python may not find it yet.

    Windows' own curl triggers that. It checks the certificate too: False means Windows does not trust the server either.
    """
    curl = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
    try:
        return subprocess.run([curl, "-sSIL", "--max-time", "12", "-o", "NUL", url], creationflags=0x08000000, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


class HttpError(Exception):
    def __init__(self, status: int, message: str, kind: str = "", retry_after: float = 0):
        super().__init__(message)
        self.status, self.message, self.kind, self.retry_after = status, message, kind, retry_after


class Link:
    """Talks to one API host. warm() may be called while you are still speaking, so the handshake costs no waiting."""

    def __init__(self, base_url: str):
        u = urlsplit(base_url.rstrip("/"))
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("the API address must start with https://")
        if u.scheme == "http" and u.hostname not in ("localhost", "127.0.0.1", "::1") and not u.hostname.startswith(("192.168.", "10.")):
            raise ValueError("refusing to send a key over an unencrypted connection")
        self.secure, self.host, self.port, self.prefix = u.scheme == "https", u.hostname, u.port, u.path
        self._idle: http.client.HTTPConnection | None = None
        self._idle_since = 0.0
        self._busy: http.client.HTTPConnection | None = None
        self._sock: socket.socket | None = None
        self._aborts = 0
        self.patience = 120.0                                   # seconds without a sign of life before a request counts as lost
        self._lock = threading.Lock()

    def _connect(self) -> http.client.HTTPConnection:
        try:
            return self._dial()
        except ssl.SSLCertVerificationError as e:
            log.info("certificate of %s not verified (%s); asking Windows", self.host, e.verify_message)
            if not ask_windows_to_trust(f"https://{self.host}:{self.port or 443}/"):
                raise
            _context(fresh=True)
            return self._dial()

    def _dial(self) -> http.client.HTTPConnection:
        proxy = urllib.request.getproxies().get("https") if self.secure and not urllib.request.proxy_bypass(self.host) else None
        if proxy:
            p = urlsplit(proxy if "://" in proxy else "http://" + proxy)
            c = http.client.HTTPSConnection(p.hostname, p.port or 8080, timeout=12, context=_context())
            c.set_tunnel(self.host, self.port or 443)
        elif self.secure:
            c = http.client.HTTPSConnection(self.host, self.port, timeout=12, context=_context())
        else:
            c = http.client.HTTPConnection(self.host, self.port, timeout=12)
        c.connect()
        c.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return c

    def handshake(self) -> None:
        """Connects and verifies the server, sends nothing."""
        self._connect().close()

    def warm(self) -> None:
        with self._lock:
            if self._idle and time.monotonic() - self._idle_since < 25:
                return
        try:
            c = self._connect()
        except OSError:
            return
        with self._lock:
            old, self._idle, self._idle_since = self._idle, c, time.monotonic()
        if old:
            old.close()

    def open(self, method: str, path: str, headers: dict, body: dict | None, read_timeout: float = 60):
        data = json.dumps(body).encode() if body is not None else None
        aborts = self._aborts
        for attempt in (0, 1):
            with self._lock:
                c, self._idle = self._idle, None
                fresh = c is None or time.monotonic() - self._idle_since > 25
            if fresh:
                if c:
                    c.close()
                c = self._connect()
            self._busy, self._sock = c, c.sock
            if self._aborts != aborts:                          # you interrupted while the connection was being made
                self._busy = None
                c.close()
                raise ConnectionAbortedError("interrupted")
            try:
                c.sock.settimeout(read_timeout)
                c.request(method, self.prefix + path, data, headers)
                r = c.getresponse()
                if c.sock:
                    c.sock.settimeout(max(30, read_timeout))            # an answer that has begun may pause for longer
                break
            except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError):
                c.close()
                if fresh or attempt or self._aborts != aborts:
                    raise
        if r.status >= 400:
            raw = r.read(20000)
            self._done(c, r)
            raise _error(r, raw)
        return r

    def finish(self, response) -> None:
        """Keeps the connection for the next request once a response has been read to the end."""
        self._done(self._busy, response)

    def _done(self, c, r):
        self._busy = None
        if c and r.isclosed() and not r.will_close:
            with self._lock:
                self._idle, self._idle_since = c, time.monotonic()
        elif c:
            c.close()

    def abort(self) -> None:
        """Called from another thread when you interrupt: the reading thread wakes up at once.

        Closing the handle matters: on Windows a shutdown alone leaves a thread asleep that waits for a silent server.
        """
        self._aborts += 1
        s = self._sock if self._busy else None
        if s:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            handle = s.detach()
            if handle != -1:
                socket.close(handle)


def fetch(url: str, timeout: float = 10, limit: int = 2_000_000) -> bytes:
    """One small public document, without a key and without anything about you."""
    u = urlsplit(url)
    link = Link(f"{u.scheme}://{u.netloc}")
    try:
        r = link.open("GET", u.path + ("?" + u.query if u.query else ""), {"user-agent": "JARVIS/3 (personal assistant)"}, None, timeout)
        return r.read(limit)
    finally:
        link.abort()


def _error(r, raw: bytes) -> HttpError:
    kind, msg = "", raw.decode("utf-8", "replace")[:400]
    try:
        j = json.loads(raw)
        j = j[0] if isinstance(j, list) and j else j
        e = j.get("error", j)
        if isinstance(e, dict):
            kind, msg = str(e.get("type") or e.get("code") or e.get("status") or ""), str(e.get("message") or msg)
        elif isinstance(e, str):
            msg = e
    except (ValueError, AttributeError):
        pass
    try:
        wait = float(r.getheader("retry-after") or 0)
    except ValueError:
        wait = 0
    return HttpError(r.status, msg, kind, wait)


def events(response):
    """Yields (event name, parsed JSON) from a text/event-stream response."""
    name, data = "", []
    for raw in response:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if data:
                text = "\n".join(data)
                name_, name, data = name, "", []
                if text.strip() == "[DONE]":
                    continue
                try:
                    yield name_, json.loads(text)
                except ValueError:
                    continue
            continue
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif line.startswith("event:"):
            name = line[6:].strip()
    if data and "".join(data).strip() not in ("", "[DONE]"):
        try:
            yield name, json.loads("\n".join(data))
        except ValueError:
            pass
