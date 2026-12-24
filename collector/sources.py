"""Where the listings come from. One function per source.

Each function takes a Context and returns a list of items made by make_item().
To add a source: write a function, then add it to SOURCES at the bottom.
"""

import json
import re
import xml.etree.ElementTree as ElementTree
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlencode

import yaml

from core import Fetcher, clean, find_dates, find_deadline, make_item, to_date


@dataclass
class Context:
    fetch: Fetcher
    today: date
    # Deadlines already looked up: {listing id: {"deadline": ..., "seen": ...}}
    details: dict = field(default_factory=dict)
    detail_limit: int = 20  # most detail pages one source may open per run


# ------------------------------------------------------------------- helpers

_NOT_XML = re.compile("[^\t\n\r\u0020-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
_CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"


def read_feed(raw):
    """RSS bytes to a list of plain dictionaries."""
    root = ElementTree.fromstring(_NOT_XML.sub("", raw.decode("utf-8", "replace")).strip().encode())
    entries = []
    for node in root.iter("item"):
        entry = {child.tag: child.text or "" for child in node if child.tag != "category"}
        entry["tags"] = [c.text or "" for c in node.findall("category")]
        entry["body"] = entry.get(_CONTENT) or entry.get("description", "")
        entries.append(entry)
    return entries


def fetch_feeds(ctx, urls, delay=None):
    """Read several feeds; fail only if every one of them fails."""
    entries, error = [], None
    for url in urls:
        try:
            entries += read_feed(ctx.fetch.get(url, delay=delay))
        except Exception as problem:  # one bad page must not lose the others
            error = problem
    if error and not entries:
        raise error
    return entries


def fetch_json(ctx, url, body=None, delay=None):
    headers = {"Accept": "application/json"}
    if body is not None:
        body = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    return json.loads(ctx.fetch.get(url, data=body, headers=headers, delay=delay))


def add_details(ctx, items, read_deadline, delay):
    """Look up the deadline on each listing's own page. Answers are remembered,
    so a page is opened once. Listings not looked up yet are held back, because
    they may already be closed; a later run gets to them."""
    budget, ready = ctx.detail_limit, []
    for item in items:
        known = ctx.details.get(item["id"])
        if not known and budget > 0:
            budget -= 1
            try:
                page = clean(ctx.fetch.get(item["url"], delay=delay).decode("utf-8", "replace"))
            except Exception:
                continue
            deadline = read_deadline(page)
            known = ctx.details[item["id"]] = {"deadline": deadline.isoformat() if deadline else None}
        if known:
            known["seen"] = ctx.today.isoformat()
            item["deadline"] = known["deadline"]
            ready.append(item)
    return ready


# --------------------------------------------------------------- remote jobs

_INTERN = re.compile(r"\b(intern|interns|internships?|trainee|traineeship|working student|co-op)\b", re.I)
_CONSULT = re.compile(r"\bconsult(ant|ants|ancy|ing)\b", re.I)


def job_categories(title, kind=""):
    kind = str(kind)
    categories = ["remote_jobs"]
    if re.search("intern", kind, re.I) or _INTERN.search(title):
        categories.append("internships")
    elif re.search("contract|freelance", kind, re.I) and _CONSULT.search(title):
        categories.append("consultancies")
    return categories


def salary(low, high, currency="", period=""):
    if not low and not high:
        return ""
    amounts = " to ".join(f"{int(float(v)):,}" for v in (low, high) if v)
    return f"Pay: {' '.join(p for p in (currency, amounts, period) if p)}. "


def remote_ok(ctx):
    return [make_item(
        "Remote OK", job["position"], job["url"], job_categories(job["position"]),
        organisation=job.get("company"), location=job.get("location") or "Remote",
        posted=job.get("date"),
        summary=salary(job.get("salary_min"), job.get("salary_max"), "USD") + clean(job.get("description")))
        for job in fetch_json(ctx, "https://remoteok.com/api") if job.get("position")]


def we_work_remotely(ctx):
    items = []
    for job in read_feed(ctx.fetch.get("https://weworkremotely.com/remote-jobs.rss")):
        company, _, title = job["title"].partition(": ")
        if not title:
            company, title = "", company
        body = re.sub(r"^.*?URL:\s*\S+", "", clean(job["description"]))
        items.append(make_item(
            "We Work Remotely", title, job["link"], job_categories(title, job.get("type")),
            organisation=company, location=job.get("region") or "Remote",
            posted=job.get("pubDate"), deadline=job.get("expires_at"), summary=body))
    return items


def jobicy(ctx):
    data = fetch_json(ctx, "https://jobicy.com/api/jobs?count=100")
    return [make_item(
        "Jobicy", job["jobTitle"], job["url"], job_categories(clean(job["jobTitle"]), job.get("jobType")),
        organisation=job.get("companyName"), location=f"Remote: {job.get('jobGeo') or 'Anywhere'}",
        posted=job.get("pubDate"), deadline=job.get("expiryDate"),
        summary=salary(job.get("salaryMin"), job.get("salaryMax"), job.get("salaryCurrency"),
                       job.get("salaryPeriod")) + clean(job.get("jobExcerpt")))
        for job in data["jobs"]]


def himalayas(ctx):
    base = "https://himalayas.app/jobs/api/search?"
    queries = [{"sort": "recent", "page": p} for p in (1, 2, 3)]
    queries += [{"sort": "recent", "employment_type": "Intern", "page": p} for p in (1, 2)]
    queries += [{"sort": "recent", "employment_type": "Contractor", "q": "consultant", "page": p} for p in (1, 2)]
    items = []
    for query in queries:
        for job in fetch_json(ctx, base + urlencode(query))["jobs"]:
            places = job.get("locationRestrictions") or []
            where = ", ".join(places[:3]) + (f" + {len(places) - 3} more" if len(places) > 3 else "")
            items.append(make_item(
                "Himalayas", job["title"], job["applicationLink"],
                job_categories(job["title"], job.get("employmentType")),
                organisation=job.get("companyName"), location=f"Remote: {where or 'Worldwide'}",
                posted=job.get("pubDate"), deadline=job.get("expiryDate"),
                summary=salary(job.get("minSalary"), job.get("maxSalary"), job.get("currency"),
                               job.get("salaryPeriod")) + clean(job.get("excerpt"))))
    return items


def arbeitnow(ctx):
    data = fetch_json(ctx, "https://www.arbeitnow.com/api/job-board-api")["data"]
    return [make_item(
        "Arbeitnow", job["title"], job["url"], job_categories(job["title"], job.get("job_types")),
        organisation=job.get("company_name"), location=f"Remote: {job.get('location') or 'Germany'}",
        posted=job.get("created_at"), summary=job.get("description"))
        for job in data if job.get("remote") is True]


# ------------------------------------------------------------ United Nations

def un_careers(ctx):
    items = []
    for job in read_feed(ctx.fetch.get("https://careers.un.org/jobfeed")):
        text = re.sub(r"(?i)<br\s*/?>", "\n", job["description"].replace("&lt;", "<").replace("&gt;", ">"))
        facts = dict(re.findall(r"^\s*([A-Z][\w/ ]+?)\s*:[ \t]*(.*?)\s*$", text, re.M))
        kind, level = facts.get("Recruitment Type", ""), facts.get("Level", "")
        categories = ["un_jobs"]
        if "Intern" in kind:
            categories.append("internships")
        elif "Consultant" in kind or "Contractor" in kind:
            categories.append("consultancies")
        about = [kind, f"Level {level}" if level else "", facts.get("Job Network", ""), facts.get("Job Family", "")]
        items.append(make_item(
            "UN Careers", job["title"], job["link"], categories,
            organisation=facts.get("Department/Office") or "United Nations",
            location=facts.get("Duty Station", "").title(),
            posted=facts.get("Posted Date"), deadline=facts.get("Deadline"),
            summary=". ".join(part for part in about if part) + "."))
    return items


# -------------------------------------------------------- grants and funding

_RESEARCH_AGENCY = re.compile(
    r"National Institutes of Health|National Science Foundation|Office of Science|Research|"
    r"Institute of Standards|Naval|Geological Survey|NASA|DARPA|Institute of Education Sciences", re.I)
_MEETING = re.compile(r"\b(conferences?|scientific meetings?|symposi(um|a)|workshops?)\b", re.I)


def grants_gov(ctx):
    def search(**extra):
        reply = fetch_json(ctx, "https://api.grants.gov/v1/api/search2",
                           {"rows": 1500, "oppStatuses": "posted", **extra})
        return reply["data"]["oppHits"]

    items = []
    for hit in search():
        title, agency = clean(hit["title"]), clean(hit.get("agency"))
        research = _RESEARCH_AGENCY.search(agency) or re.search(r"\bresearch\b", title, re.I)
        categories = ["research_funding"] if research else ["grants"]
        if _MEETING.search(title) and re.search(r"support|grant|fund|R13", title, re.I):
            categories.append("conference_funding")
        items.append(make_item(
            "Grants.gov", title, f"https://www.grants.gov/search-results-detail/{hit['id']}", categories,
            organisation=agency, location="United States",
            posted=hit.get("openDate"), deadline=hit.get("closeDate"),
            summary=f"US federal funding opportunity {hit.get('number', '')}. "
                    "Check the listing for who can apply; some are open to US organisations only."))
    return items


_EU_PORTAL = "https://ec.europa.eu/info/funding-tenders/opportunities/"


def eu_funding(ctx):
    """The European Commission's own daily file of every call for proposals."""
    raw = ctx.fetch.get(_EU_PORTAL + "data/referenceData/grantsTenders.json")
    items = []
    for call in json.loads(raw)["fundingData"]["GrantTenderObj"]:
        if (call.get("status") or {}).get("abbreviation") != "Open" or call.get("type") != 1:
            continue
        dates = sorted(d for d in map(to_date, call.get("deadlineDatesLong") or []) if d and d >= ctx.today)
        if not dates:
            continue
        programme = call.get("frameworkProgramme") or {}
        research = re.search(r"horizon|euratom|research", f"{programme.get('abbreviation')} {programme.get('description')}", re.I)
        title = call["title"] if call["title"] != call["identifier"] else call.get("callTitle")
        items.append(make_item(
            "EU Funding & Tenders", title,
            f"{_EU_PORTAL}portal/screen/opportunities/topic-details/{call['identifier']}",
            ["research_funding"] if research else ["project_funding", "grants"],
            organisation="European Commission", location="EU and associated countries",
            posted=call.get("plannedOpeningDateLong") or call.get("publicationDateLong"), deadline=dates[0],
            summary=f"{programme.get('description') or 'EU programme'}. {clean(call.get('callTitle'))}. "
                    f"Topic {call['identifier']}."))
    return items


def ukri(ctx):
    feed = "https://www.ukri.org/opportunity/feed/"
    items = []
    for call in fetch_feeds(ctx, [feed, feed + "?paged=2", feed + "?paged=3"]):
        business = "Innovate UK" in call["tags"]
        items.append(make_item(
            "UKRI", call["title"], call["link"], ["project_funding"] if business else ["research_funding"],
            organisation=f"UKRI ({', '.join(call['tags'][:2])})" if call["tags"] else "UKRI",
            location="United Kingdom", posted=call.get("pubDate"),
            summary=re.split(r"<p aria-label", call["description"])[0]))

    def closing_date(page):
        match = re.search(r"Closing date:\s*(.{0,60})", page)
        dates = find_dates(match[1]) if match else []
        return dates[0] if dates else None

    return add_details(ctx, [i for i in items if i], closing_date, delay=1.5)


# ------------------------------------------------- opportunity news websites

_MONEY = r"grants?|fund(?:s|ed|ing)?|scholarships?|travel support|sponsored|bursar(?:y|ies)|stipends?|[$€£]\s?\d"


def news_categories(title, tags, excerpt=""):
    """Sort a news post by its title. Posts that fit nothing are left out."""
    found = []
    title = title.replace("Monetary Fund", "")
    has = lambda pattern, text=title: re.search(pattern, text, re.I)
    if has(r"^\d+\+? .*(scholarships|opportunities|grants)|closing soon|final call|hours left|\bessay\b"):
        return []  # round-ups, reminders and essay contests
    if has(r"\bcall for (papers|abstracts|posters)"):
        found.append("calls_for_papers")
    if _INTERN.search(title):
        found.append("internships")
    if _CONSULT.search(title):
        found.append("consultancies")
    event = has(r"\b(conferences?|summit|symposium|congress|forum|workshop|general assembly|dialogue)\b")
    if (event and has(_MONEY, f"{title} {excerpt}")) or has(r"\btravel (grants?|awards?|bursar)"):
        found.append("conference_funding")
    if not has("undergraduate") and has(r"\b(research|postdoc\w*|ph\.?d|doctoral|scientists?)\b") and has(_MONEY + r"|fellowships?|awards?|studentships?"):
        found.append("research_funding")
    if has(r"call for proposals|\bprojects?\b|accelerator|incubator|innovation fund|challenge fund|seed fund|"
           r"start-?ups?|entrepreneur|\bfund for\b") and not found:
        found.append("project_funding")
    if has(r"\bgrants?\b") or ("Grants" in tags and has(_MONEY)):
        found.append("grants")
    return found


def news_site(name, feeds):
    def collect(ctx):
        items = []
        for post in fetch_feeds(ctx, feeds, delay=2):
            excerpt = re.split(r"The post ", clean(post.get("description")))[0]
            categories = news_categories(clean(post["title"]), post["tags"], excerpt)
            summary = re.sub(r"^(Application )?Deadline:.{0,80}?(?=(Applications|Are|The|Apply)\b)", "", excerpt)
            items.append(make_item(
                name, post["title"], post["link"], categories, posted=post.get("pubDate"),
                deadline=find_deadline(post.get("description")) or find_deadline(post["body"]),
                summary=summary))
        return items
    return collect


# ---------------------------------------------------------- calls for papers

def ccf_deadlines(ctx):
    conferences = yaml.load(ctx.fetch.get("https://ccfddl.github.io/conference/allconf.yml"),
                            Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    items = []
    for conference in conferences:
        for edition in conference.get("confs") or []:
            dates = [to_date(str(t.get("deadline"))) for t in edition.get("timeline") or []]
            dates = sorted(d for d in dates if d and d >= ctx.today)
            if not dates:
                continue
            items.append(make_item(
                "CCF Deadlines", f"{conference['title']} {edition['year']}: {conference['description']}",
                edition["link"], ["calls_for_papers"], organisation=conference["title"],
                location=edition.get("place"), deadline=dates[0],
                summary=f"Computer science conference, {edition.get('date')}. Paper submissions are open."))
    return items


def confs_tech(ctx):
    base = "https://raw.githubusercontent.com/tech-conferences/conference-data/main/conferences/"
    topics = ("general data javascript python security devops ux leadership java php golang "
              "opensource android ios api testing accessibility product").split()
    urls = [f"{base}{year}/{topic}.json" for year in (ctx.today.year, ctx.today.year + 1) for topic in topics]

    def load(url):
        try:
            return fetch_json(ctx, url, delay=0.3)  # static files on a CDN
        except Exception as error:
            return error

    replies = [load(url) for url in urls]
    if all(isinstance(reply, Exception) for reply in replies):
        raise replies[0]
    items = []
    for talk in (t for reply in replies if isinstance(reply, list) for t in reply):
        if not talk.get("cfpUrl") or not talk.get("cfpEndDate") or talk["cfpEndDate"] < ctx.today.isoformat():
            continue
        place = ", ".join(talk[k] for k in ("city", "country") if talk.get(k))
        items.append(make_item(
            "confs.tech", f"{talk['name']} {talk['startDate'][:4]}: call for speakers", talk["cfpUrl"],
            ["calls_for_papers"], organisation=talk["name"], location=place or "Online",
            deadline=talk["cfpEndDate"],
            summary=f"Tech conference starting {talk['startDate']}. Talk proposals are open."))
    return items


def wikicfp(ctx):
    subjects = ["social science", "education", "health", "engineering", "environment",
                "economics", "humanities", "artificial intelligence"]
    feeds = ["http://www.wikicfp.com/cfp/rss?" + urlencode({"cat": s}) for s in subjects]
    items = {}
    for call in fetch_feeds(ctx, feeds, delay=5.5):
        short, _, name = clean(call["title"]).partition(" : ")
        brackets = re.findall(r"\[([^\[\]]*)\]", call["description"])
        when = brackets[-1] if brackets else ""
        dates = find_dates(when)
        if dates and dates[0] <= ctx.today:
            continue
        item = make_item(
            "WikiCFP", name or short, call["link"], ["calls_for_papers"], organisation=short,
            location=brackets[-2] if len(brackets) > 1 else "",
            summary=f"Academic call for papers. Event dates: {when or 'see listing'}.",
            event_start=dates[0] if dates else None)
        if item:
            items.setdefault(item["id"], item)

    def submission_deadline(page):
        match = re.search(r"Submission Deadline\s*(.{0,20})", page)
        dates = find_dates(match[1]) if match else []
        return dates[0] if dates else None

    return add_details(ctx, list(items.values()), submission_deadline, delay=5.5)


# ------------------------------------------------------------------ registry

@dataclass
class Source:
    name: str
    home: str
    collect: object
    # True: the source returns its full list, so anything missing has closed.
    # False: it returns only the newest posts, so older live ones are kept.
    complete: bool = False
    keep_days: int = 60  # how long a post that has left the feed is kept
    credit: str = ""
    news: bool = False


_OD, _OFA = "https://opportunitydesk.org/", "https://www.opportunitiesforafricans.com/"
_OFY, _OC = "https://opportunitiesforyouth.org/", "https://www.opportunitiescircle.com/"

SOURCES = [
    Source("UN Careers", "https://careers.un.org/", un_careers, True),
    Source("Grants.gov", "https://www.grants.gov/", grants_gov, True),
    Source("EU Funding & Tenders", _EU_PORTAL + "portal/screen/home", eu_funding, True),
    Source("UKRI", "https://www.ukri.org/opportunity/", ukri, credit="CC BY-NC-SA 4.0"),
    Source("Remote OK", "https://remoteok.com/", remote_ok, keep_days=7),
    Source("We Work Remotely", "https://weworkremotely.com/", we_work_remotely, keep_days=7),
    Source("Jobicy", "https://jobicy.com/", jobicy, keep_days=7),
    Source("Himalayas", "https://himalayas.app/", himalayas, keep_days=7),
    Source("Arbeitnow", "https://www.arbeitnow.com/", arbeitnow, keep_days=7),
    Source("Opportunity Desk", _OD, news_site("Opportunity Desk", [
        _OD + "feed/", _OD + "feed/?paged=2", _OD + "feed/?paged=3", _OD + "feed/?paged=4",
        _OD + "category/internships/feed/", _OD + "category/grants/feed/"]), news=True),
    Source("Opportunities For Africans", _OFA, news_site("Opportunities For Africans", [
        _OFA + "feed/", _OFA + "feed/?paged=2", _OFA + "feed/?paged=3", _OFA + "?s=conference&feed=rss2",
        _OFA + "category/internships/feed/", _OFA + "category/grants/feed/"]), news=True),
    Source("Opportunities for Youth", _OFY, news_site("Opportunities for Youth", [
        _OFY + "feed/", _OFY + "category/conferences/feed/", _OFY + "category/conferences/feed/?paged=2",
        _OFY + "category/conferences/feed/?paged=3", _OFY + "category/conferences/feed/?paged=4",
        _OFY + "category/grants/feed/", _OFY + "category/grants/feed/?paged=2"]), news=True),
    Source("Opportunities Circle", _OC, news_site("Opportunities Circle", [
        _OC + "feed/", _OC + "feed/?paged=2"]), news=True),
    Source("CCF Deadlines", "https://ccfddl.com/", ccf_deadlines, True, credit="MIT licence"),
    Source("confs.tech", "https://confs.tech/", confs_tech, True, credit="MIT licence"),
    Source("WikiCFP", "http://www.wikicfp.com/", wikicfp, credit="CC BY-SA 3.0"),
]


def run_all(ctx, sources):
    """Collect every source at once. Returns {name: (items, error)}."""
    def run(source):
        try:
            return [item for item in source.collect(ctx) if item], None
        except Exception as error:
            return [], f"{type(error).__name__}: {error}"[:200]

    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(zip((s.name for s in sources), pool.map(run, sources)))
