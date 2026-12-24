"""Shared helpers: polite fetching, text cleaning, dates, duplicates, expiry."""

import gzip
import hashlib
import html
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

USER_AGENT = "OpportunitiesBot/1.0 (opportunity listing; links back to every source)"
BOT_NAME = "opportunitiesbot"

CATEGORIES = {
    "remote_jobs": "Remote jobs",
    "un_jobs": "UN jobs",
    "grants": "Grants",
    "project_funding": "Project funding",
    "research_funding": "Research funding & grants",
    "conference_funding": "Conference funding",
    "internships": "Internships",
    "consultancies": "Consultancies",
    "calls_for_papers": "Calls for papers",
}


# ---------------------------------------------------------------- robots.txt

def parse_robots(text):
    """Return the (allow, pattern) rules that apply to this bot."""
    groups, agents, rules, in_rules = [], [], [], False
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if in_rules:
                groups.append((agents, rules))
                agents, rules, in_rules = [], [], False
            agents.append(value.lower())
        elif key in ("allow", "disallow") and agents:
            in_rules = True
            if value:
                rules.append((key == "allow", value))
    groups.append((agents, rules))
    own = [r for a, rs in groups if any(x != "*" and x in BOT_NAME for x in a if x) for r in rs]
    return own or [r for a, rs in groups if "*" in a for r in rs]


def robots_allows(rules, path):
    """Longest matching rule wins, and Allow wins a tie (RFC 9309)."""
    best = (-1, True)
    for allow, pattern in rules:
        regex = re.escape(pattern).replace(r"\*", ".*")
        if regex.endswith(r"\$"):
            regex = regex[:-2] + "$"
        if re.match(regex, path):
            best = max(best, (len(pattern), allow))
    return best[1]


class Fetcher:
    """Fetches one page at a time per host, with a pause, obeying robots.txt."""

    def __init__(self, delay=1.5, timeout=45):
        self.delay, self.timeout = delay, timeout
        self._robots, self._last, self._locks = {}, {}, {}
        self._guard = threading.Lock()

    def _open(self, url, data=None, headers=None):
        request = urllib.request.Request(
            url, data=data, headers={
            "User-Agent": USER_AGENT, "Accept-Encoding": "gzip", **(headers or {})})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            raw = response.read()
        return gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw

    def _rules(self, parts):
        if parts.netloc not in self._robots:
            try:
                raw = self._open(f"{parts.scheme}://{parts.netloc}/robots.txt")
                rules = parse_robots(raw.decode("utf-8", "replace"))
            except urllib.error.HTTPError as error:
                if error.code >= 500:
                    raise
                rules = []  # no robots.txt means no restrictions
            self._robots[parts.netloc] = rules
        return self._robots[parts.netloc]

    def get(self, url, data=None, headers=None, delay=None):
        parts = urlsplit(url)
        with self._guard:
            lock = self._locks.setdefault(parts.netloc, threading.Lock())
        with lock:
            path = parts.path + (f"?{parts.query}" if parts.query else "")
            if not robots_allows(self._rules(parts), path):
                raise PermissionError(f"robots.txt does not allow {url}")
            for attempt in (1, 2):
                wait = self._last.get(parts.netloc, 0) + (delay or self.delay) - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                try:
                    return self._open(url, data, headers)
                except urllib.error.HTTPError as error:
                    if error.code < 500 or attempt == 2:
                        raise
                except (TimeoutError, urllib.error.URLError):
                    if attempt == 2:
                        raise
                finally:
                    self._last[parts.netloc] = time.monotonic()


# ---------------------------------------------------------------------- text

def clean(text):
    """HTML or plain text in, one line of plain text out."""
    text = html.unescape(str(text or ""))
    text = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", text)
    text = html.unescape(re.sub(r"<[^>]*>", " ", text))
    text = "".join(c for c in text if c.isspace() or unicodedata.category(c)[0] != "C")
    return re.sub(r"\s+", " ", text).strip()


def shorten(text, limit=240):
    text = clean(text)
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:.-–") + "…"


# --------------------------------------------------------------------- dates

MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
          r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
_DATE_FORMS = [
    (re.compile(r"(\d{4})-(\d{2})-(\d{2})"), "ymd"),
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "mdy"),
    (re.compile(_MONTH + r"\s+(\d{1,2})(?:st|nd|rd|th)?\s*,?\s+(\d{4})\b", re.I), "mdy"),
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?(?:\s+of)?\s+" + _MONTH + r",?\s+(\d{4})\b", re.I), "dmy"),
]


def find_dates(text):
    """Every date in the text, in reading order. Slashed dates are US style."""
    found = []
    for regex, order in _DATE_FORMS:
        for match in regex.finditer(text or ""):
            part = dict(zip(order, match.groups()))
            month = part["m"]
            month = int(month) if month.isdigit() else MONTHS[month[:3].lower()]
            try:
                found.append((match.start(), date(int(part["y"]), month, int(part["d"]))))
            except ValueError:
                pass
    return [d for _, d in sorted(found)]


def to_date(value):
    """A date from a timestamp, an ISO / US / written date, or an RSS date."""
    if value in (None, ""):
        return None
    if isinstance(value, (datetime, date)):
        return value.date() if isinstance(value, datetime) else value
    if isinstance(value, (int, float)) or str(value).isdigit():
        number = int(value)
        if number > 10 ** 11:
            number //= 1000
        return datetime.fromtimestamp(number, timezone.utc).date()
    dates = find_dates(str(value))
    if dates:
        return dates[0]
    try:
        return parsedate_to_datetime(str(value)).date()
    except (TypeError, ValueError, IndexError):
        return None


_DEADLINE_WORD = re.compile(
    r"deadline|clos(?:es|ing)(?: date| on)?|apply (?:by|before)|due (?:by|date|on)|"
    r"applications? (?:close|due)|no later than|submitted by", re.I)


def find_deadline(text):
    """The latest date written right after a deadline phrase, if there is one."""
    text = clean(text)
    dates = []
    for match in _DEADLINE_WORD.finditer(text):
        window = re.split(r"\.\s+[A-Z]", text[match.end():match.end() + 110])[0]
        dates += find_dates(window)
    return max(dates) if dates else None


# --------------------------------------------------------------------- items

_TRACKING = re.compile(r"^(utm_|ref$|fbclid|gclid)", re.I)


def canonical_url(url):
    parts = urlsplit(url)
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not _TRACKING.match(k)))
    host = parts.netloc.lower().removeprefix("www.")
    return urlunsplit(("https", host, parts.path.rstrip("/"), query, ""))


def make_item(source, title, url, categories, organisation="", location="",
              deadline=None, posted=None, summary="", event_start=None):
    """Build one listing in the common format, or None if it is unusable."""
    title, url = clean(title), str(url or "").strip()
    if not title or urlsplit(url).scheme not in ("http", "https"):
        return None
    categories = [c for c in CATEGORIES if c in set(categories)]
    if not categories:
        return None
    iso = lambda value: (lambda d: d.isoformat() if d else None)(to_date(value))
    return {
        "id": hashlib.sha1(canonical_url(url).encode()).hexdigest()[:12],
        "title": shorten(title, 200),
        "organisation": shorten(organisation, 120),
        "categories": categories,
        "location": shorten(location, 90),
        "deadline": iso(deadline),
        "posted": iso(posted),
        "summary": shorten(summary),
        "url": url,
        "source": source,
        **({"event_start": iso(event_start)} if event_start else {}),
    }


def is_live(item, today, max_age=60):
    """Not past its deadline and, when it has none, not too old to trust."""
    if item.get("deadline"):
        return item["deadline"] >= today.isoformat()
    if item.get("event_start") and item["event_start"] <= today.isoformat():
        return False
    seen = item.get("posted") or item.get("first_seen")
    return not seen or seen >= (today - timedelta(days=max_age)).isoformat()


_FILLER = set("the a an of for to in on at and or by with from apply application applications "
              "call open now fully funded up worth program programme".split())


def _words(text):
    text = unicodedata.normalize("NFKD", text.lower())
    words = re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c)))
    return frozenset(w for w in words if w not in _FILLER)


def _merge(kept, extra):
    merged = set(kept["categories"]) | set(extra["categories"])
    kept["categories"] = [c for c in CATEGORIES if c in merged]
    for field in ("deadline", "posted", "organisation", "location", "summary"):
        if not kept.get(field) and extra.get(field):
            kept[field] = extra[field]


def deduplicate(items, fuzzy_sources=()):
    """Merge repeats: same link, same title + organisation, or (between the
    news-style sources, which reword titles) nearly the same title."""
    kept, by_id, by_name, fuzzy = [], {}, {}, []
    for item in items:
        words = _words(item["title"])
        name = (words, _words(item["organisation"]), _words(item["location"])
                if not item["source"] in fuzzy_sources else "")
        twin = by_id.get(item["id"])
        if not twin and item["organisation"]:
            twin = by_name.get(name)
        if not twin and item["source"] in fuzzy_sources:
            for other_words, other in fuzzy:
                same = len(words & other_words) / max(1, len(words | other_words))
                numbers = {w for w in words if w.isdigit()} == {w for w in other_words if w.isdigit()}
                if same >= 0.7 and numbers:
                    twin = other
                    break
        if twin:
            _merge(twin, item)
            continue
        kept.append(item)
        by_id[item["id"]] = item
        by_name[name] = item
        if item["source"] in fuzzy_sources:
            fuzzy.append((words, item))
    return kept
