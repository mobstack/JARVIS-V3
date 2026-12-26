"""The web, for reading: Obscura, a small browser without a window, plus search and weather.

Obscura is the one installed as an extension in Claude, or a copy in engines\\obscura. JARVIS starts his own private
instance over its MCP interface (one JSON message per line), so it shares no pages or sign-ins with Claude or with your
own browser. It starts when it is first needed and ends with the speech helper after a rest. Obscura itself refuses
local files and home-network addresses.
"""
from __future__ import annotations

import base64
import html
import itertools
import json
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, urljoin, urlsplit

from .brain.net import fetch
from .log import log
from .worker.client import tie_to_parent

PAGE = 7000                                                              # characters of a page handed over at a time
CHALLENGE = re.compile(r"captcha|just a moment|attention required|are you a robot|unusual traffic|access denied|google\.com/sorry", re.I)

READ = r"""(()=>{const r=document.querySelector('article')&&document.querySelectorAll('article').length==1?document.querySelector('article'):document.querySelector('#mw-content-text,main,[role=main]')||document.body||document.documentElement;
const c=r.cloneNode(true);c.querySelectorAll('script,style,nav,footer,aside,noscript,svg,template,[role=navigation],.navbox,.mw-editsection,sup.reference').forEach(e=>e.remove());
c.querySelectorAll('p,div,li,h1,h2,h3,h4,h5,h6,tr,br,section,dt,dd').forEach(e=>e.after('\n'));c.querySelectorAll('td,th,span,a').forEach(e=>e.after(' '));
return JSON.stringify({url:location.href,title:document.title,text:c.textContent.replace(/[^\S\n]+/g,' ').replace(/\s*\n\s*/g,'\n').trim().slice(0,60000)})})()"""
LINKS = r"""JSON.stringify([...document.querySelectorAll('a[href]')].slice(0,600).map(a=>[a.textContent.replace(/\s+/g,' ').trim().slice(0,90),a.href]))"""
RESULTS = r"""JSON.stringify([...document.querySelectorAll('li.b_algo')].slice(0,6).map(e=>[(e.querySelector('h2')||{}).textContent||'',(e.querySelector('h2 a')||{}).href||'',((e.querySelector('.b_caption p,p')||{}).textContent||'').replace(/\s+/g,' ').slice(0,320)]))"""


class BrowserError(Exception):
    """The message explains to the assistant, in plain words, what did not work."""


def find_obscura(engines: Path) -> Path | None:
    own = engines / "obscura" / "obscura.exe"
    if own.exists():
        return own
    found = []
    for base, pattern in ((os.environ.get("LOCALAPPDATA"), "Claude-Data/*/Claude Extensions/*obscura*/server/obscura.exe"), (os.environ.get("APPDATA"), "Claude*/Claude Extensions/*obscura*/server/obscura.exe")):
        if base:
            found += Path(base).glob(pattern)
    return max(found, key=lambda p: p.stat().st_mtime, default=None)


def real_address(url: str) -> str:
    """Bing wraps its results in a counting link; the true address is inside it."""
    u = urlsplit(url)
    if (u.hostname or "").endswith("bing.com"):
        q = parse_qs(u.query)
        if q.get("u", [""])[0].startswith("a1"):
            raw = q["u"][0][2:]
            try:
                return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
            except ValueError:
                return url
        if q.get("url"):
            return q["url"][0]
    return url


def site(url: str) -> str:
    return (urlsplit(url).hostname or url).removeprefix("www.")


class Browser:
    def __init__(self, engines: Path):
        self.engines = engines
        self.seen: set[str] = set()                                      # addresses found on pages and in results: following these gives nothing away
        self.results: list[tuple[str, str]] = []                         # (title, address) of the last search
        self.controls: dict[str, str] = {}
        self.text = self.url = self.title = ""
        self.last_used = 0.0
        self._at = 0
        self._ids = itertools.count(1)
        self._proc: subprocess.Popen | None = None
        self._job = None
        self._replies: queue.Queue = queue.Queue()
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- the program
    @property
    def available(self) -> bool:
        return find_obscura(self.engines) is not None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _start(self) -> None:
        exe = find_obscura(self.engines)
        if exe is None:
            raise BrowserError("The Obscura browser is not installed. It can be added as an extension in Claude.")
        env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSWORD", k, re.I)}
        self._proc = subprocess.Popen([str(exe), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=0x08000000, env=env)
        self._job = tie_to_parent(self._proc, self._job)
        self._replies = queue.Queue()
        threading.Thread(target=self._listen, args=(self._proc, self._replies), name="browser-replies", daemon=True).start()
        self._request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "jarvis", "version": "3"}}, 10)
        self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})
        log.info("browser started (pid %s)", self._proc.pid)

    @staticmethod
    def _listen(proc, replies) -> None:
        try:
            for line in proc.stdout:
                try:
                    replies.put(json.loads(line))
                except ValueError:
                    continue
        except (OSError, ValueError):
            pass
        replies.put(None)

    def _write(self, message: dict) -> None:
        try:
            self._proc.stdin.write(json.dumps(message).encode() + b"\n")
            self._proc.stdin.flush()
        except (OSError, ValueError, AttributeError) as e:
            raise BrowserError("the browser stopped") from e

    def _request(self, method: str, params: dict, timeout: float, turn=None):
        i, end = next(self._ids), time.monotonic() + timeout
        self._write({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
        while True:
            try:
                r = self._replies.get(timeout=0.1)
            except queue.Empty:
                if turn is not None and turn.cancelled or time.monotonic() > end:
                    self.stop()                                          # it is busy with something nobody waits for; a new one starts in a tenth of a second
                    raise BrowserError("interrupted" if turn is not None and turn.cancelled else "the page took too long to load") from None
                continue
            if r is None:
                self.stop()
                raise BrowserError("the browser stopped unexpectedly")
            if r.get("id") == i:
                if "error" in r:
                    raise BrowserError(str(r["error"].get("message", "the browser refused"))[:300])
                return r.get("result") or {}

    def tool(self, name: str, turn=None, /, timeout: float = 25, **args) -> str:
        with self._lock:
            self.last_used = time.monotonic()
            if not self.running:
                self._start()
            r = self._request("tools/call", {"name": name, "arguments": args}, timeout, turn)
            self.last_used = time.monotonic()
        text = "\n".join(c.get("text", "") for c in r.get("content", ()) if c.get("type") == "text")
        if r.get("isError"):
            raise BrowserError(text.removeprefix("Error: ").splitlines()[0][:300] if text.strip() else "the browser could not do that")
        return text

    def _ask(self, script: str, turn=None):
        try:
            return json.loads(self.tool("browser_evaluate", turn, expression=script))
        except ValueError:
            return None

    def rest_if_idle(self, seconds: float) -> bool:
        if self.running and time.monotonic() - self.last_used > seconds:
            log.info("browser idle: closing it")
            self.stop()
        return not self.running

    def stop(self) -> None:
        p, self._proc = self._proc, None
        if p and p.poll() is None:
            p.kill()
        self.controls = {}

    # ---------------------------------------------------------------- pages
    def open(self, url: str, turn=None) -> str:
        url = url.strip()
        url = url if re.match(r"[a-z][a-z0-9+.-]*:", url, re.I) and not re.match(r"[\w.-]+:\d+(/|$)", url) else "https://" + url
        if urlsplit(url).scheme.lower() not in ("http", "https") or not urlsplit(url).hostname:
            raise BrowserError("only web addresses can be opened")
        self.text = self.url = self.title = ""                           # a failed visit must not leave the previous page behind as if it were this one
        self.tool("browser_navigate", turn, url=url, waitUntil="load")
        return self.read(turn)

    def read(self, turn=None) -> str:
        """The current page from the top."""
        page = self._ask(READ, turn)
        if not page:
            raise BrowserError("the page could not be read")
        self.url, self.title, self.text, self._at = page["url"], page["title"], page["text"], 0
        if CHALLENGE.search(f"{self.title} {self.url}") and len(self.text) < 3000:
            raise BrowserError(f"{site(self.url)} only lets people in, not assistants. Try another source, or open it in the user's own browser")
        for _, href in self._ask(LINKS, turn) or ():
            self.seen.add(href)
        return f"{self.title}\n{self.url}\n\n" + (self.more() if self.text else "The page has no readable text.")

    def more(self) -> str:
        if self._at >= len(self.text):
            return "That is the end of the page." if self.text else "No page is open."
        part = self.text[self._at:self._at + PAGE]
        self._at += PAGE
        return part + ("\n(There is more: action more.)" if self._at < len(self.text) else "")

    def list_controls(self, turn=None) -> str:
        listing = self.tool("browser_interactive_elements", turn, limit=80)
        self.controls = {m.group(1): m.group(2).strip() for m in re.finditer(r"^ref=(\S+)\s+(.*)$", listing, re.M)}
        return listing or "Nothing on this page can be clicked or filled in."

    def link_of(self, ref: str, turn=None) -> str:
        """Where a link leads, or "" when the control is not a link."""
        if not re.match(r"a\b", self.controls.get(ref, "")):
            return ""
        try:
            href = self.tool("browser_get_attribute", turn, ref=ref, name="href").strip().strip('"')
        except BrowserError:
            return ""
        full = urljoin(self.url, href)
        return full if href and not href.startswith("#") and full.startswith(("http://", "https://")) else ""

    def click(self, ref: str, turn=None) -> str:
        self.tool("browser_click", turn, ref=ref)
        if turn is not None:
            turn.wait(0.8)
        return self.read(turn)

    def fill(self, ref: str, value: str, turn=None) -> str:
        self.tool("browser_fill", turn, ref=ref, value=value)
        return "Filled in."

    # ---------------------------------------------------------------- search
    def search(self, query: str, turn=None) -> str:
        """Web results, or headlines and encyclopedia entries when the search page has none for us."""
        found = []
        try:
            self.tool("browser_navigate", turn, url="https://www.bing.com/search?setlang=en&q=" + quote_plus(query))
            found = [(t.strip(), real_address(u), s.strip()) for t, u, s in self._ask(RESULTS, turn) or () if t and u]
            found = [r for r in found if related(query, r[0] + " " + r[2])]
        except BrowserError as e:
            if turn is not None and turn.cancelled:
                raise
            log.info("web search: %s", e)
        if len(found) < 3:
            more: dict = {}

            def look(source):
                try:
                    more[source] = source(query)
                except Exception as e:                                   # one source less
                    log.info("web search, %s: %s", source.__name__, type(e).__name__)
            sources = (headlines, encyclopedia)
            threads = [threading.Thread(target=look, args=(s,), name="search", daemon=True) for s in sources]
            for t in threads:
                t.start()
            for t in threads:
                while t.is_alive():
                    if turn is not None and turn.cancelled:
                        raise BrowserError("interrupted")
                    t.join(0.1)
            found += [r for s in sources for r in more.get(s, ())]
        if not found:
            raise BrowserError("the search brought nothing")
        self.results = [(t, u) for t, u, _ in found]
        self.seen.update(u for _, u, _ in found)
        return "\n".join(f"{i}. {t} ({site(u)})" + (f": {s}" if s else "") for i, (t, u, s) in enumerate(found, 1))


def related(query: str, text: str) -> bool:
    """Bing sometimes hands an unknown browser results about something else entirely."""
    words, text = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 3 or w.isdigit()], text.lower()
    return not words or sum(w[:6] in text for w in words) >= len(words) // 2 + 1


def _plain(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(s)))).strip()


def headlines(query: str) -> list[tuple[str, str, str]]:
    """Google News, through its public feed. The headline with its date often is the answer."""
    feed = fetch("https://news.google.com/rss" + ("/search" if query else "") + "?hl=en-US&gl=US&ceid=US:en" + ("&q=" + quote_plus(query) if query else "")).decode("utf-8", "replace")
    out = []
    for item in re.findall(r"<item>(.*?)</item>", feed, re.S)[:6]:
        part = {k: _plain(v) for k, v in re.findall(r"<(title|link|pubDate)>(.*?)</\1>", item, re.S)}
        if part.get("title") and part.get("link"):
            out.append((part["title"], part["link"], part.get("pubDate", "")[:16]))
    return out


def encyclopedia(query: str) -> list[tuple[str, str, str]]:
    found = json.loads(fetch("https://en.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=3&srsearch=" + quote_plus(query)))
    return [(r["title"] + " - Wikipedia", "https://en.wikipedia.org/wiki/" + quote_plus(r["title"].replace(" ", "_")), _plain(r["snippet"])) for r in found["query"]["search"]]


# ---------------------------------------------------------------- weather
SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
       61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
       82: "violent showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}


def weather(place: str, days: int = 3) -> str:
    """Current weather and forecast from Open-Meteo, which needs no key and gets nothing but the place."""
    hits = json.loads(fetch("https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&name=" + quote_plus(place))).get("results")
    if not hits and "," in place:
        hits = json.loads(fetch("https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&name=" + quote_plus(place.split(",")[0]))).get("results")
    if not hits:
        raise BrowserError(f"no place called {place} was found")
    h = hits[0]
    w = json.loads(fetch(f"https://api.open-meteo.com/v1/forecast?latitude={h['latitude']}&longitude={h['longitude']}&timezone=auto&forecast_days={max(1, min(7, int(days)))}"
                         "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset"))
    c, d = w["current"], w["daily"]
    lines = [f"{h['name']}, {h.get('country', '')}. Now {round(c['temperature_2m'])} °C, feels like {round(c['apparent_temperature'])}, {SKY.get(c['weather_code'], 'unsettled')}, wind {round(c['wind_speed_10m'])} km/h."]
    for i, day in enumerate(d["time"]):
        name = time.strftime("%A %d %B", time.strptime(day, "%Y-%m-%d"))
        rain = d["precipitation_probability_max"][i]
        lines.append(f"{name}: {SKY.get(d['weather_code'][i], 'unsettled')}, {round(d['temperature_2m_min'][i])} to {round(d['temperature_2m_max'][i])} °C, chance of rain or snow {rain if rain is not None else '?'}%, "
                     f"sun {d['sunrise'][i][-5:]} to {d['sunset'][i][-5:]}")
    return "\n".join(lines)
