"""Your calendar and mailbox, read only.

Calendar: the private address (iCal, .ics) that Google, Outlook and others give out for a calendar.
Mail:     IMAP with an app password. The inbox is opened read-only, so nothing is marked as read, moved or sent.
Both secrets live in Windows Credential Manager (keys.py) under "calendar" and "mail".
"""
from __future__ import annotations

import datetime as dt
import email
import email.policy
import email.utils
import html
import imaplib
import re
import threading

from . import keys

UTC = dt.timezone.utc
DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
SERVERS = {"gmail.com": "imap.gmail.com", "googlemail.com": "imap.gmail.com", "icloud.com": "imap.mail.me.com", "me.com": "imap.mail.me.com", "yahoo.com": "imap.mail.yahoo.com",
           "seznam.cz": "imap.seznam.cz", "azet.sk": "imap.azet.sk", "centrum.sk": "imap.centrum.sk", "zoznam.sk": "imap.zoznam.sk", "gmx.com": "imap.gmx.com", "gmx.de": "imap.gmx.net", "web.de": "imap.web.de"}


class AccountError(Exception):
    """The message explains in plain words what did not work."""


def patiently(work, turn=None, seconds: float = 25):
    """Runs something slow so that pressing the talk key still interrupts at once."""
    out: dict = {}

    def run():
        try:
            out["value"] = work()
        except Exception as e:
            out["error"] = e
    t = threading.Thread(target=run, name="account", daemon=True)
    t.start()
    for _ in range(int(seconds * 10)):
        t.join(0.1)
        if not t.is_alive():
            if "error" in out:
                raise out["error"]
            return out["value"]
        if turn is not None and turn.cancelled:
            raise AccountError("interrupted")
    raise AccountError("the service did not answer in time")


# ---------------------------------------------------------------- calendar
def _components(text: str) -> list[tuple[str, dict]]:
    """Every component with its properties: name -> list of (parameters, value). Nested ones follow their parent."""
    stack, out = [], []
    for line in re.sub(r"\r?\n[ \t]", "", text).splitlines():
        m = re.match(r'([A-Za-z0-9-]+)((?:;[^=:;]+=(?:"[^"]*"|[^;:]*))*):(.*)$', line)
        if not m:
            continue
        name, value = m.group(1).upper(), m.group(3)
        if name == "BEGIN":
            c = (value.upper(), {"in": stack[-1] if stack else None})
            stack.append(c)
            out.append(c)
        elif name == "END":
            if stack:
                stack.pop()
        elif stack:
            params = {k.upper(): v.strip('"') for k, v in re.findall(r';([^=:;]+)=("[^"]*"|[^;:]*)', m.group(2))}
            stack[-1][1].setdefault(name, []).append((params, value))
    return out


def _naive(value: str) -> dt.datetime:
    v = value.strip().rstrip("Z")
    return dt.datetime.strptime(v, "%Y%m%dT%H%M%S" if "T" in v else "%Y%m%d")


def _nth(year: int, month: int, rule: str) -> dt.date | None:
    """"-1SU": the last Sunday of the month."""
    m = re.fullmatch(r"([+-]?\d+)?([A-Z]{2})", rule)
    n, day = int(m.group(1) or 1), DAYS.index(m.group(2))
    first = dt.date(year, month, 1)
    last = (dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1))
    d = first + dt.timedelta(days=(day - first.weekday()) % 7 + 7 * (n - 1)) if n > 0 else last - dt.timedelta(days=(last.weekday() - day) % 7 + 7 * (-n - 1))
    return d if d.month == month else None


def _rule(p: dict) -> dict:
    return dict(x.split("=", 1) for x in p["RRULE"][0][1].upper().split(";") if "=" in x) if "RRULE" in p else {}


class _Zone:
    """A time zone as the calendar file itself describes it: Python on Windows has no list of its own."""

    def __init__(self):
        self.parts = []

    def add(self, p):
        sign, h, m = re.match(r"([+-])(\d\d)(\d\d)", p["TZOFFSETTO"][0][1]).groups()
        self.parts.append((_naive(p["DTSTART"][0][1]), dt.timedelta(hours=int(h), minutes=int(m)) * (-1 if sign == "-" else 1), _rule(p)))

    def offset(self, t: dt.datetime) -> dt.timedelta:
        best = None
        for start, off, rule in self.parts:
            starts = [start]
            if rule.get("BYDAY") and rule.get("BYMONTH"):
                for y in (t.year - 1, t.year):
                    d = _nth(y, int(rule["BYMONTH"]), rule["BYDAY"])
                    if d and d >= start.date():
                        starts.append(dt.datetime.combine(d, start.time()))
            for s in starts:
                if s <= t and (best is None or s > best[0]):
                    best = s, off
        return best[1] if best else self.parts[0][1]


def _local(params: dict, value: str, zones: dict) -> dt.datetime:
    t = _naive(value)
    if value.strip().endswith("Z"):
        return t.replace(tzinfo=UTC).astimezone()
    z = zones.get(params.get("TZID"))
    return (t - z.offset(t)).replace(tzinfo=UTC).astimezone() if z and z.parts and "T" in value else t.astimezone()


def _repeat(start: dt.datetime, r: dict, until: dt.datetime):
    """The wall-clock times of a repeating event, in order, up to a day."""
    every, freq, left = max(1, int(r.get("INTERVAL", 1))), r.get("FREQ"), int(r.get("COUNT", 10**6))
    end = min(until, _naive(r["UNTIL"]) + dt.timedelta(days=1)) if "UNTIL" in r else until
    by, months = [x for x in r.get("BYDAY", "").split(",") if x], [int(x) for x in r.get("BYMONTH", "").split(",") if x]
    monthdays = [int(x) for x in r.get("BYMONTHDAY", "").split(",") if x]
    for i in range(0, 40000):
        days: list[dt.date] = []
        if freq == "DAILY":
            d = start.date() + dt.timedelta(days=i * every)
            period = d
            days = [d] if not by or DAYS[d.weekday()] in by else []
        elif freq == "WEEKLY":
            period = start.date() - dt.timedelta(days=start.weekday()) + dt.timedelta(weeks=i * every)
            days = [period + dt.timedelta(days=DAYS.index(b[-2:])) for b in by] or [period + dt.timedelta(days=start.weekday())]
        elif freq in ("MONTHLY", "YEARLY"):
            n = start.year * 12 + start.month - 1 + i * every * (12 if freq == "YEARLY" else 1)
            period = dt.date(n // 12, n % 12 + 1, 1)
            for month in months if freq == "YEARLY" and months else [period.month]:
                y = period.year
                if by:
                    for b in by:
                        nth = r.get("BYSETPOS", "") + b if not re.match(r"[+-]?\d", b) and r.get("BYSETPOS") else b
                        days += [d for d in ([_nth(y, month, nth)] if re.match(r"[+-]?\d", nth) else [_nth(y, month, f"{k}{b}") for k in range(1, 6)]) if d]
                else:
                    size = (dt.date(y + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)).day
                    days += [dt.date(y, month, k if k > 0 else size + 1 + k) for k in (monthdays or [start.day]) if 0 < (k if k > 0 else size + 1 + k) <= size]
            if freq == "MONTHLY" and months and period.month not in months:
                days = []
        else:
            yield start                                                  # hourly and the like: at least the first one
            return
        for d in sorted(set(days)):
            t = dt.datetime.combine(d, start.time())
            if t < start:
                continue
            if t > end or left <= 0:
                return
            left -= 1
            yield t
        if dt.datetime.combine(period, dt.time()) > end:
            return


def events(text: str, a: dt.datetime, b: dt.datetime) -> list[tuple[dt.datetime, dt.datetime, bool, str, str]]:
    """(start, end, all day, title, place) of everything between two local times, repeating events included."""
    if "BEGIN:VCALENDAR" not in text[:2000]:
        raise AccountError("that address does not lead to a calendar")
    parts, zones = _components(text), {}
    for kind, p in parts:
        if kind == "VTIMEZONE":
            zones[p["TZID"][0][1]] = p["zone"] = _Zone()
        elif kind in ("STANDARD", "DAYLIGHT") and p["in"] and "zone" in p["in"][1] and "TZOFFSETTO" in p and "DTSTART" in p:
            p["in"][1]["zone"].add(p)
    todo = [p for kind, p in parts if kind == "VEVENT" and "DTSTART" in p]
    moved = {(p["UID"][0][1], _local(*p["RECURRENCE-ID"][0], zones)) for p in todo if "RECURRENCE-ID" in p and "UID" in p}
    plain = lambda p, k: re.sub(r"\\([,;\\])", r"\1", re.sub(r"\\[nN]", " ", p[k][0][1])).strip() if k in p else ""           # noqa: E731
    out = []
    for p in todo:
        if plain(p, "STATUS").upper() == "CANCELLED":
            continue
        try:
            params, value = p["DTSTART"][0]
            whole, first = "T" not in value, _naive(value)
            if "DTEND" in p:
                lasts = _local(*p["DTEND"][0], zones) - _local(params, value, zones)
            else:
                m = re.fullmatch(r"P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", plain(p, "DURATION"))
                lasts = dt.timedelta(**dict(zip(("weeks", "days", "hours", "minutes", "seconds"), (int(x or 0) for x in m.groups())))) if m else dt.timedelta(days=1 if whole else 0)
            r = _rule(p) if "RECURRENCE-ID" not in p else {}
            gone = {_local(q, v, zones) for q, vs in p.get("EXDATE", ()) for v in vs.split(",")}
            limit = None
            if "UNTIL" in r:
                limit = _local({}, r["UNTIL"], zones) if "T" in r["UNTIL"] else (_naive(r["UNTIL"]) + dt.timedelta(days=1)).astimezone() - dt.timedelta(seconds=1)
            for t in _repeat(first, r, b.replace(tzinfo=None) + dt.timedelta(days=2)) if r else [first]:
                s = _local(params, t.strftime("%Y%m%d" if whole else "%Y%m%dT%H%M%S") + ("Z" if value.endswith("Z") else ""), zones)
                if s >= b or limit and s > limit:
                    break
                if (s + lasts > a or s >= a) and s not in gone and not (r and (plain(p, "UID"), s) in moved):
                    out.append((s, s + lasts, whole, plain(p, "SUMMARY") or "Untitled", plain(p, "LOCATION")))
        except (ValueError, KeyError, AttributeError, OverflowError):
            continue                                                     # one odd entry must not hide the others
    return sorted(out, key=lambda e: (e[0], not e[2]))


# ---------------------------------------------------------------- both
class Accounts:
    def __init__(self, config, load=keys.load, fetch=None, connect=None):
        self.config, self._load, self._fetch, self._connect = config, load, fetch, connect or self._imap

    @property
    def has_calendar(self) -> bool:
        return bool(self._load("calendar"))

    @property
    def has_mail(self) -> bool:
        return bool(self.config["mail.address"] and self._load("mail"))

    def agenda(self, first: dt.date, days: int, turn=None) -> list:
        url = re.sub(r"^webcals?://", "https://", self._load("calendar").strip(), flags=re.I)
        if not url.lower().startswith("https://"):
            raise AccountError("the calendar address must start with https")
        fetch = self._fetch
        if fetch is None:
            from .brain.net import fetch
        try:
            raw = patiently(lambda: fetch(url, limit=20_000_000), turn)
        except AccountError:
            raise
        except Exception as e:                                           # never with the address: it is a secret
            raise AccountError(f"the calendar could not be read ({type(e).__name__}{f' {e.status}' if hasattr(e, 'status') else ''})") from None
        a = dt.datetime.combine(first, dt.time()).astimezone()
        b = dt.datetime.combine(first + dt.timedelta(days=days), dt.time()).astimezone()
        return events(raw.decode("utf-8", "replace"), a, b)

    # -- mail
    def _imap(self):
        from .brain.net import _context
        address = self.config["mail.address"].strip()
        domain = address.rpartition("@")[2].lower()
        server = self.config["mail.server"].strip() or SERVERS.get(domain, "imap." + domain)
        try:
            m = imaplib.IMAP4_SSL(server, 993, ssl_context=_context(), timeout=12)
        except OSError as e:
            raise AccountError(f"the mail server {server} cannot be reached ({type(e).__name__})") from None
        try:
            m.login(address, self._load("mail").replace(" ", "") if "gmail" in server else self._load("mail"))
        except imaplib.IMAP4.error:
            m.shutdown()
            raise AccountError("the mail server refused the address or the app password") from None
        return m

    def _with_inbox(self, work, turn):
        def run():
            m = self._connect()
            try:
                m.select("INBOX", readonly=True)
                return work(m)
            except imaplib.IMAP4.error as e:
                raise AccountError(f"the mail server did not understand: {e}") from None
            finally:
                try:
                    m.logout()
                except (OSError, imaplib.IMAP4.error):
                    pass
        return patiently(run, turn)

    def mails(self, unread: bool = False, query: str = "", count: int = 12, turn=None) -> tuple[int, list[dict]]:
        """(how many match, the newest of them)"""
        def work(m):
            if query:
                m.literal = query.encode("utf-8")
                gmail = "X-GM-EXT-1" in m.capabilities
                ok, data = m.uid("SEARCH", "CHARSET", "UTF-8", *(("UNSEEN",) if unread else ()), "X-GM-RAW" if gmail else "TEXT")
            else:
                since = (dt.date.today() - dt.timedelta(days=14)).strftime("%d-%b-%Y")
                ok, data = m.uid("SEARCH", *(("UNSEEN",) if unread else ()), "SINCE", since)
            ids = (data[0] or b"").split()
            newest, out = ids[-count:], []
            if newest:
                _, got = m.uid("FETCH", b",".join(newest).decode(), "(UID FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                for item in got:
                    if isinstance(item, tuple):
                        h = email.message_from_bytes(item[1], policy=email.policy.default)
                        name, address = email.utils.parseaddr(str(h["From"] or ""))
                        try:
                            when = email.utils.parsedate_to_datetime(str(h["Date"])).astimezone()
                        except (TypeError, ValueError):
                            when = None
                        out.append({"id": int(re.search(rb"UID (\d+)", item[0]).group(1)), "unread": b"\\Seen" not in item[0], "from": name or address, "address": address, "subject": str(h["Subject"] or "(no subject)")[:200], "when": when})
            return len(ids), sorted(out, key=lambda x: -x["id"])
        return self._with_inbox(work, turn)

    def mail(self, uid: int, turn=None) -> str:
        def work(m):
            _, got = m.uid("FETCH", str(int(uid)), "(BODY.PEEK[]<0.2000000>)")
            raw = next((g[1] for g in got if isinstance(g, tuple)), None)
            if raw is None:
                raise AccountError("there is no such message")
            return readable(raw)
        return self._with_inbox(work, turn)


def readable(raw: bytes, limit: int = 6000) -> str:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    body = msg.get_body(("plain", "html"))
    try:
        text = body.get_content() if body is not None else ""
    except (LookupError, ValueError, KeyError):
        text = (body.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if body is not None and body.get_content_subtype() == "html":
        text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?i)<br[^>]*>|</p>|</div>|</tr>", "\n", re.sub(r"(?is)<(style|script|head)\b.*?</\1>", " ", text))))
    text = re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\xa0\u200b\u200c\u00ad\u034f]+", " ", text)).strip()
    files = [a.get_filename() for a in msg.iter_attachments() if a.get_filename()] if msg.is_multipart() else []
    return f"From: {msg['From']}\nSubject: {msg['Subject']}\nDate: {msg['Date']}\n" + (f"Attachments: {', '.join(files)}\n" if files else "") + "\n" + text[:limit] + (" (and so on)" if len(text) > limit else "")


def clock(t: dt.datetime) -> str:
    return f"{t.hour % 12 or 12}{f':{t.minute:02d}' if t.minute else ''} {'a.m.' if t.hour < 12 else 'p.m.'}"


def describe(found: list, days: int, first: dt.date) -> str:
    if not found:
        return "Nothing in the calendar" + (f" for {first:%A %d %B}." if days == 1 else f" from {first:%A %d %B} for {days} days.")
    lines, day = [], None
    for s, e, whole, title, place in found:
        d = max(s.date(), first)
        if d != day:
            day = d
            lines.append(f"{d:%A %d %B}:")
        lines.append(f"- {'all day' if whole else f'{s:%H:%M} to {e:%H:%M}' if e > s else f'{s:%H:%M}'}: {title}" + (f" ({place[:120]})" if place else ""))
    return "\n".join(lines[:80])
