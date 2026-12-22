"""Opens every link a list answer would use, and keeps only the ones that still lead somewhere.

Search engines keep pages long after they stop being true. These checks are plain code: the model never
decides whether a link is alive, and can't put a rejected one back.

URLs come from the open web, so fetching is locked down: public addresses only, checked again on every
redirect, with limits on time and size.
"""

from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import re
import socket
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Awaitable, Callable, Iterable
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from syntra.event_log import EventLog

MAX_BYTES = 1_500_000
MAX_REDIRECTS = 4
PAGE_SECONDS = 7.0
MAX_POSTING_AGE_DAYS = 90
JUNIOR_MAX_YEARS = 2  # a posting asking for more than this at minimum isn't junior
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SyntraLinkCheck/1.0)",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en",
}

JOB_GOAL = re.compile(r"\b(jobs?|openings?|vacanc(?:y|ies)|hiring|internships?|roles?|positions?)\b", re.I)
JUNIOR_GOAL = re.compile(r"\b(junior|entry[- ]level|freshers?|graduates?|interns?(?:hips?)?|trainee)\b", re.I)
CLOSED = re.compile(
    r"no longer (?:available|accepting|open|active|taking applications)"
    r"|(?:job|role|position|posting|vacancy|listing|opening)s?\b[^.!?]{0,40}\b(?:has been filled|is filled|has (?:been )?(?:closed|expired)|is (?:now )?closed|has ended|was removed|doesn.t exist)"
    r"|applications? (?:are|is|have|has)(?: now)?(?: been)? closed"
    r"|(?:job|position) (?:expired|not found)|page (?:not found|doesn.t exist|can.t be found)|we can.t (?:seem to )?find (?:the|that|this) page",
    re.I,
)
APPLY = re.compile(r"\bapply (?:now|for this|to this|here|online|on |with |via )|\beasy apply\b|\bsubmit (?:your )?application\b|>\s*apply\s*<", re.I)
LISTING_TITLE = re.compile(r"\b\d+\+?\s.{0,60}\b(?:jobs|vacancies|openings|internships)\b|\b(?:jobs|vacancies|openings|internships) (?:in|for)\b", re.I)
LISTING_PATH = re.compile(r"(?:-jobs?(?:-in-[a-z-]+)?|/jobs|/careers|/search|-vacancies)(?:\.html?)?/?$|/q-[^/]*-jobs\.html|/jobs/(?:search|[a-z-]+-jobs)", re.I)
SOCIAL = re.compile(r"(?:^|\.)(?:facebook|instagram|twitter|x|reddit|youtube|pinterest|threads|quora|t|telegram)\.(?:com|net|me)$", re.I)
SENIOR = re.compile(r"\b(?:senior|sr\.?|lead|principal|staff|head|director|manager|iii|iv)\b", re.I)
PLACE = re.compile(r"\b(?:in|near|around|at)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)")
SAME_PLACE = [{"bengaluru", "bangalore"}, {"mumbai", "bombay"}, {"gurugram", "gurgaon"}, {"chennai", "madras"}, {"kolkata", "calcutta"}, {"pune", "poona"}]
YEARS = re.compile(r"\b(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*)?\+?\s*(?:years?|yrs?)\b(?=[^.\n]{0,40}(?:experience|exp\b))|experience[^.\n]{0,30}?\b(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*)?(?:years?|yrs?)", re.I)
COMMON_WORDS = {"find", "list", "show", "give", "junior", "senior", "entry", "level", "jobs", "job", "openings", "opening", "with", "apply", "links", "link", "the", "and", "for", "near", "roles", "role", "hiring", "fresher"}

OPEN, UNKNOWN, CLOSED_STATE, LISTING = "open", "unknown", "closed", "listing"


class Blocked(Exception):
    """The address is not one a server should fetch."""


@dataclass
class Page:
    url: str
    status: int = 0
    body: str = ""


@dataclass
class Check:
    state: str
    note: str
    url: str
    text: str = ""
    posted: str | None = None
    links: list[tuple[str, str]] = field(default_factory=list)
    posting: dict[str, str] = field(default_factory=dict)


Fetch = Callable[[str], Awaitable[Page]]
Search = Callable[[str], Awaitable[list[dict[str, Any]]]]


# ---- Fetching ----


async def _public_address(host: str) -> str:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise Blocked("no such site") from None
    addresses = sorted({i[4][0] for i in infos}, key=lambda a: ":" in a)
    if not addresses or not all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses):
        raise Blocked("not a public site")
    return addresses[0]


async def fetch_page(url: str) -> Page:
    """GET a public web page. Connects to the exact address that was checked, so DNS can't change in between."""
    async with httpx.AsyncClient(headers=HEADERS, timeout=PAGE_SECONDS, follow_redirects=False, trust_env=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.port not in (None, 80, 443):
                raise Blocked("not a normal web address")
            address = await _public_address(parts.hostname)
            netloc = f"[{address}]" if ":" in address else address
            request = client.build_request(
                "GET", urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, "")),
                headers={"Host": parts.hostname}, extensions={"sni_hostname": parts.hostname},
            )
            response = await client.send(request, stream=True)
            try:
                if response.is_redirect:
                    url = urljoin(url, response.headers["location"])
                    continue
                body = b""
                if "html" in response.headers.get("content-type", "html"):
                    async for chunk in response.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            break
                return Page(url, response.status_code, body.decode(response.encoding or "utf-8", "replace"))
            finally:
                await response.aclose()
    raise Blocked("too many redirects")


# ---- Reading a page ----


def _text(source: str) -> str:
    source = re.sub(r"(?is)<(script|style|noscript|svg|template)\b.*?</\1>", " ", source)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", source))).strip()


def _postings(source: str) -> list[dict[str, Any]]:
    """schema.org JobPosting records: what the site itself tells search engines about the job."""
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            kind = node.get("@type")
            if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
                found.append(node)
            for key in ("@graph", "mainEntity", "itemListElement", "item"):
                walk(node.get(key))

    for block in re.findall(r"(?is)<script[^>]*ld\+json[^>]*>(.*?)</script>", source):
        try:
            walk(json.loads(block.strip(), strict=False))
        except ValueError:
            continue
    return found


def _facts(posting: dict[str, Any]) -> dict[str, str]:
    """Company, title and place exactly as the site publishes them."""
    org = posting.get("hiringOrganization")
    company = org.get("name") if isinstance(org, dict) else org
    places = posting.get("jobLocation") or []
    names = []
    for place in places if isinstance(places, list) else [places]:
        address = place.get("address") if isinstance(place, dict) else place
        name = address.get("addressLocality") if isinstance(address, dict) else address
        for one in name if isinstance(name, list) else [name]:
            if isinstance(one, str) and one.strip() and one.strip() not in names:
                names.append(one.strip())
    remote = "TELECOMMUTE" in str(posting.get("jobLocationType"))
    where = "Remote" if remote else ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    facts = {"company": company, "title": posting.get("title"), "location": where}
    return {k: _text(str(v))[:120] for k, v in facts.items() if v}


def _day(value: Any) -> date | None:
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(value or ""))
    try:
        return date(*map(int, match.groups())) if match else None
    except ValueError:
        return None


def _anchors(source: str, base: str) -> list[tuple[str, str]]:
    out = []
    for href, label in re.findall(r"""(?is)<a\b[^>]*?href=["']([^"'#]+)["'][^>]*>(.*?)</a>""", source):
        text = _text(label)
        if 5 < len(text) < 140:
            out.append((urljoin(base, html.unescape(href)), text))
    return out


def _nice(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def _lost_the_job(asked: str, landed: str) -> bool:
    """A dead posting often sends you to the home page or a search page instead of saying so."""
    a, b = urlsplit(asked), urlsplit(landed)
    if a.path.rstrip("/") == b.path.rstrip("/"):
        return False
    ids = re.findall(r"\d{5,}", a.path)
    return b.path in ("", "/") or "expired" in landed.lower() or (bool(ids) and not any(i in landed for i in ids) and a.hostname == b.hostname)


def place_names(goal: str) -> set[str]:
    """The place asked for, with its other common names. Empty when none was named."""
    match = PLACE.search(goal)
    if not match:
        return set()
    name = match.group(1).lower()
    return next((group for group in SAME_PLACE if name in group), {name})


def rule_out(url: str, title: str, *, junior: bool) -> Check | None:
    """What the address and title alone give away, before anything is opened."""
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    if SOCIAL.search(host) or (host.endswith("linkedin.com") and not parts.path.startswith("/jobs")):
        return Check(CLOSED_STATE, "A social media post, not a page where you can apply.", url)
    if junior and SENIOR.search(title) and not JUNIOR_GOAL.search(title):
        return Check(CLOSED_STATE, "A senior role.", url)
    return None


def is_listing(url: str, title: str) -> bool:
    return bool(LISTING_TITLE.search(title) or LISTING_PATH.search(urlsplit(url).path) or re.search(r"\bjobs(?: today| now)?$", re.split(r"\s[|–—-]\s", title)[0].strip(), re.I))


def judge(asked: str, page: Page, *, job: bool, junior: bool, today: date, title: str = "", places: set[str] = frozenset()) -> Check:  # type: ignore[assignment]
    """Decide what a page says about itself. "open" needs positive evidence; silence is "unknown"."""
    url = page.url
    if page.status in (404, 410):
        return Check(CLOSED_STATE, "The page no longer exists.", url)
    if job and page.status != 200 and is_listing(url, title):
        return Check(LISTING, "A page of many jobs, not one opening.", url)
    if page.status != 200 or not page.body:
        return Check(UNKNOWN, "The site doesn't allow automatic checks.", url)
    text = _text(page.body)
    if not job:
        return Check(OPEN, "The page opens.", url, text)

    page_title = _text((re.search(r"(?is)<title[^>]*>(.*?)</title>", page.body) or ["", ""])[1])
    postings = _postings(page.body)
    if _lost_the_job(asked, url):
        return Check(CLOSED_STATE, "The link now leads to a different page.", url)
    if len(postings) > 1 or (not postings and (is_listing(url, page_title) or is_listing(url, title))):
        return Check(LISTING, "A page of many jobs, not one opening.", url, links=_anchors(page.body, url))
    posted = None
    if postings:
        until, since = _day(postings[0].get("validThrough")), _day(postings[0].get("datePosted"))
        if until and until < today:
            return Check(CLOSED_STATE, f"Applications closed on {_nice(until)}.", url)
        if since and (today - since).days > MAX_POSTING_AGE_DAYS:
            return Check(CLOSED_STATE, f"Posted on {_nice(since)}, more than {MAX_POSTING_AGE_DAYS} days ago.", url)
        posted = _nice(since) if since else None
        if junior and SENIOR.search(str(postings[0].get("title") or "")):
            return Check(CLOSED_STATE, "A senior role.", url)
        text = _text(str(postings[0].get("description") or "")) + " " + text
    closed = CLOSED.search(text)
    if closed:
        return Check(CLOSED_STATE, f'The page says "{closed.group(0).strip()[:80]}".', url)
    if junior:
        years = [int(a or b) for a, b in YEARS.findall(text)]
        if years and years[0] > JUNIOR_MAX_YEARS:
            return Check(CLOSED_STATE, f"Asks for {years[0]} or more years of experience.", url)
    if places:
        # Trust the posting's own location field; otherwise the title, address and opening lines, not a "similar jobs" list.
        where = json.dumps(postings[0].get("jobLocation") or "") if postings else ""
        where = (where if len(where) > 4 else f"{page_title} {title} {url} {text[:1500]}").lower()
        remote = bool(postings) and "TELECOMMUTE" in str(postings[0].get("jobLocationType"))
        if not remote and not any(p in where for p in places):
            return Check(CLOSED_STATE, "Not in the place you asked for.", url)
        if remote and posted:
            posted += ", remote"
    if postings or APPLY.search(page.body) or APPLY.search(text):
        return Check(OPEN, f"Posted {posted}." if posted else "The page is up and takes applications.", url, text, posted, posting=_facts(postings[0]) if postings else {})
    return Check(UNKNOWN, "The page opens, but doesn't clearly show an open job.", url, text)


# ---- Using it in a run ----


def plain_goal(goal: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"</?[a-z_]+>", " ", goal)).strip()


def wanted(goal: str) -> int:
    """How many results the person asked for, if they said."""
    numbers = [int(n) for n in re.findall(r"\b\d{1,2}\b(?!\s*(?:\+|-|–|to|years?|yrs?|days?|km|lakh|lpa|%))", goal, re.I)]
    return next((n for n in numbers if 1 <= n <= 25), 5)


def _key(url: str) -> str:
    parts = urlsplit(str(url).strip())
    return f"{(parts.hostname or '').removeprefix('www.')}{parts.path.rstrip('/')}".lower() + (f"?{parts.query}" if re.search(r"id|jk|job", parts.query, re.I) else "")


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{2,}", text.lower()))


def item_link(item: dict[str, Any]) -> str | None:
    links = [(k, v) for k, v in item.items() if isinstance(v, str) and v.lower().startswith(("http://", "https://"))]
    return next((v for k, v in links if "apply" in k.lower()), links[0][1] if links else None)


def _row_from_page(shape: list[str], source: dict[str, Any]) -> dict[str, Any] | None:
    facts = {**(source.get("posting") or {}), "link": source["url"]}
    meaning = (("link", r"link|url"), ("company", r"company|employer|organi[sz]ation"), ("location", r"location|city|place"), ("title", r"title|role|position|name"))
    row = {name: facts.get(next((fact for fact, words in meaning if re.search(words, name, re.I)), "")) for name in shape}
    return row if row and all(row.values()) else None


class LinkChecker:
    def __init__(self, *, event_log: EventLog | None = None, fetch: Fetch = fetch_page, today: Callable[[], date] | None = None) -> None:
        self.event_log = event_log
        self._fetch = fetch
        self._today = today or (lambda: datetime.now(timezone.utc).date())

    @staticmethod
    def applies(plan: dict[str, Any]) -> bool:
        fields = " ".join(plan.get("required_item_fields") or [])
        return plan.get("deliverable_type") == "list" and bool(re.search(r"link|url", fields, re.I))

    async def _check(self, url: str, title: str, *, job: bool, junior: bool, places: set[str]) -> Check:
        early = rule_out(url, title, junior=junior) if job else None
        if early:
            return early
        try:
            page = await asyncio.wait_for(self._fetch(url), PAGE_SECONDS + 1)
            return judge(url, page, job=job, junior=junior, today=self._today(), title=title, places=places)
        except Blocked as exc:
            return Check(CLOSED_STATE, f"The link can't be opened: {exc}.", url)
        except httpx.ConnectError:
            return Check(CLOSED_STATE, "The site can't be reached.", url)
        except (httpx.HTTPError, TimeoutError, httpx.InvalidURL, ValueError):
            return Check(UNKNOWN, "The site didn't answer in time.", url)

    async def refine(
        self, goal: str, evidence: list[dict[str, Any]], *, run_id: str, seconds: float, more: Search | None = None
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """(usable, left out). Follows pages of many jobs to single ones, and searches once more if too few are open."""
        goal = plain_goal(goal)
        job, junior = bool(JOB_GOAL.search(goal)), bool(JUNIOR_GOAL.search(goal))
        end, need = time.monotonic() + seconds, wanted(goal)
        places = place_names(goal) if job else set()
        topic = _words(goal) - COMMON_WORDS - places
        seen: set[str] = set()
        kept: list[dict[str, Any]] = []
        dropped: list[dict[str, Any]] = []

        async def round_of(batch: Iterable[dict[str, Any]], follow: bool) -> None:
            fresh = []
            for e in batch:
                if _key(e["url"]) not in seen:
                    seen.add(_key(e["url"]))
                    fresh.append(e)
            left = end - time.monotonic()
            if not fresh or left < 1:
                return
            tasks = [asyncio.create_task(self._check(e["url"], e.get("title", ""), job=job, junior=junior, places=places)) for e in fresh]
            try:
                await asyncio.wait(tasks, timeout=left)
            finally:
                for task in tasks:
                    task.cancel()
            inside: list[dict[str, Any]] = []
            for e, task in zip(fresh, tasks):
                done = task.done() and not task.cancelled()
                check = task.result() if done else Check(UNKNOWN, "There was no time left to check it.", e["url"])
                row = {**e, "url": check.url, "link_status": check.state, "link_note": check.note}
                if check.state in (OPEN, UNKNOWN):
                    if check.text:
                        row["snippet"] = check.text[:1500]
                    if check.posting:
                        row["posting"] = check.posting
                    if _key(check.url) not in {_key(k["url"]) for k in kept}:
                        seen.add(_key(check.url))
                        kept.append(row)
                    continue
                dropped.append(row)
                host = urlsplit(check.url).hostname
                matches = [
                    {"url": u, "title": t, "snippet": "", "source": e.get("source", "")}
                    for u, t in check.links
                    if urlsplit(u).hostname == host and len(topic & _words(t)) >= min(2, len(topic)) and not LISTING_TITLE.search(t)
                ]
                inside += matches[:6]
            if follow and inside:
                await round_of(inside[:14], follow=False)

        def open_count() -> int:
            return sum(k["link_status"] == OPEN for k in kept)

        await round_of(evidence, follow=job)
        if more is not None and open_count() < need and end - time.monotonic() > 5:
            try:
                extra = await asyncio.wait_for(more(goal), max(1, (end - time.monotonic()) / 2))
            except Exception:  # a failed second search leaves what the first one found
                extra = []
            await round_of(extra, follow=job)

        kept.sort(key=lambda k: (k["link_status"] != OPEN, (k.get("posting") or {}).get("location") == "Remote"))
        if self.event_log is not None:
            self.event_log.append(
                run_id=run_id, event_type="tool_call", agent="researcher",
                message=f"Opened {len(kept) + len(dropped)} links: {open_count()} open, {len(kept) - open_count()} not confirmed, {len(dropped)} left out",
                data={"checked": [{k: r[k] for k in ("url", "link_status", "link_note")} for r in kept + dropped]},
            )
        return kept, dropped

    def enforce(self, goal: str, items: list[Any], fields: list[str], kept: list[dict[str, Any]], dropped: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
        """Only items whose link passed survive, whatever the model wrote. Returns (items, summary, verification)."""
        by_key = {_key(e["url"]): e for e in kept}
        today = _nice(self._today())
        out: list[dict[str, Any]] = []
        used: set[str] = set()

        def add(row: dict[str, Any], source: dict[str, Any]) -> None:
            used.add(_key(source["url"]))
            row["link_check"] = f"Open on {today}" if source["link_status"] == OPEN else f"Not confirmed. {source['link_note']}"
            out.append(row)
        for item in items:
            link = item_link(item) if isinstance(item, dict) else None
            source = by_key.get(_key(link)) if link else None
            if source is None or _key(source["url"]) in used:
                continue
            name = next((str(v) for k, v in item.items() if "company" in k.lower() or k.lower() == "name"), "")
            if name and not (_words(name) - {"pvt", "ltd", "private", "limited", "inc", "the"}) & _words(f"{source.get('title', '')} {source.get('snippet', '')} {source['url']}"):
                continue  # the name isn't on the page it is supposed to come from
            add({k: (source["url"] if v == link else v) for k, v in item.items()}, source)

        # The model tends to stop early. Fill up from open pages whose own data answers every field asked for.
        shape = [k for k in out[0] if k != "link_check"] if out else fields
        for source in kept:
            if len(out) >= wanted(goal):
                break
            if source["link_status"] == OPEN and _key(source["url"]) not in used:
                row = _row_from_page(shape, source)
                if row:
                    add(row, source)
        out.sort(key=lambda r: not r["link_check"].startswith("Open"))
        good = sum(r["link_check"].startswith("Open") for r in out)
        unsure, bad = len(out) - good, sum(d["link_status"] == CLOSED_STATE for d in dropped)

        noun = "opening" if JOB_GOAL.search(goal) else "result"
        parts = [f"{good} {noun}{'' if good == 1 else 's'} open when checked on {today}." if good else f"No {noun}s could be confirmed as open on {today}."]
        if unsure:
            parts.append(f"{unsure} more could not be confirmed, so check {'it' if unsure == 1 else 'them'} before relying on {'it' if unsure == 1 else 'them'}.")
        if bad:
            parts.append(f"{bad} closed, expired or unsuitable {'link was' if bad == 1 else 'links were'} left out.")
        if len(out) < wanted(goal) and re.search(r"\b\d{1,2}\b", plain_goal(goal)):
            parts.append("The list was not padded to reach the number you asked for.")
        checks = [
            {
                "claim": " · ".join(str(v) for k, v in r.items() if k != "link_check" and not str(v).startswith("http"))[:200],
                "verdict": "verified" if r["link_check"].startswith("Open") else "unverified",
                "evidence": r["link_check"], "evidence_url": item_link(r), "evidence_source": "link_check",
            }
            for r in out
        ]
        summary = " ".join(parts)
        return out, summary, {
            "total_claims": len(out), "verified_claims": good, "flagged_claims": unsure,
            "confidence": round(good / len(out), 4) if out else 0.0, "checks": checks, "final_text": summary,
        }


def usable(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Saved evidence keeps what was left out, for the record. Agents only get the rest."""
    return [e for e in evidence if e.get("link_status") in (None, OPEN, UNKNOWN)]
