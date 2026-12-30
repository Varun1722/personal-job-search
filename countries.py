"""Job sites that belong to one country or a few, and that career-ops has no reader for.

Every reader takes (q, country codes) and returns jobber jobs. All pages are public, read logged out
and allowed by the site's robots.txt. LINKS lists the sites that refuse automated reading: the page
shows those as links to open by hand.
"""
from __future__ import annotations

import html
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup

sys.path.append(str(Path(__file__).parent / "vendor" / "jobber"))
from sources import job  # noqa: E402  (jobber)

EU = {"AT", "BE", "BG", "CH", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU", "IE", "IS", "IT", "LT", "LU", "LV",
      "MT", "NL", "NO", "PL", "PT", "RO", "SE", "SI", "SK"}


def _get(url: str, **params) -> requests.Response:
    for wait in (1, 5):  # every site is read by one thread, so this is one request a second per site
        time.sleep(wait)
        r = requests.get(url, params=params, timeout=40, headers={"User-Agent": "Mozilla/5.0 (compatible; JobFinder/1.0; personal job search)"})
        if r.status_code < 500:  # a server error is often gone on the second try
            break
    r.raise_for_status()
    return r


def _page(url: str, **params) -> BeautifulSoup:
    return BeautifulSoup(_get(url, **params).content, "html.parser")


def _text(node) -> str:
    return " ".join(node.get_text(" ").split()) if node else ""


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def ago(text: str) -> str | None:
    """"Posted 3 weeks ago" -> ISO date."""
    if re.search(r"\b(today|just now|hours?|minutes?)\b", text, re.I):
        return date.today().isoformat()
    if re.search(r"\byesterday\b", text, re.I):
        return (date.today() - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\s+(day|week|month|year)", text, re.I)
    return m and (date.today() - timedelta(days=int(m[1]) * {"day": 1, "week": 7, "month": 30, "year": 365}[m[2].lower()])).isoformat()


_SIGNS = {"€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR", "zł": "PLN", "$": "USD"}


def pay(text: str) -> dict:
    """"zł 24k–37k / month" or "65,000–90,000 SEK a month" -> jobber salary fields. Empty when no currency is named."""
    code = re.search(r"\b(AED|SAR|QAR|CHF|SEK|NOK|DKK|CZK|HUF|PLN|EUR|GBP|USD|CAD|RON|ISK|KRW)\b", text)
    currency = code[1] if code else next((c for sign, c in _SIGNS.items() if sign in text), None)
    found = re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*([kKM]\b)?", text)
    if not currency or not found:
        return {}
    unit = found[-1][1]  # "24–37k": the unit belongs to both numbers
    amounts = [float(n.replace(",", "")) * {"k": 1e3, "K": 1e3, "M": 1e6, "": 1}[u or (unit if float(n.replace(",", "")) < 1000 else "")] for n, u in found[:2]]
    per = re.search(r"(?:/|\ba|\bper)\s*(hour|day|week|month)", text, re.I)
    return dict(sal_min=amounts[0], sal_max=amounts[-1], currency=currency,
                interval={"hour": "hourly", "day": "daily", "week": "weekly", "month": "monthly"}[per[1].lower()] if per else "yearly")


def _recent(q: dict, url: str, parse, pages: int = 15) -> list[dict]:
    """A newest-first list, read until it is older than the search asks for."""
    out, oldest = [], (date.today() - timedelta(days=q["days"])).isoformat()
    for n in range(1, pages + 1):
        rows = parse(_page(url, **({"page": n} if n > 1 else {})))
        out += rows
        if not rows or all(j["posted"] and j["posted"] < oldest for j in rows):
            break
    return out


# ---------------- readers ----------------

def dev_jobs(host: str):
    def read(q, want):
        out = []
        for role in q["roles"]:
            for n in range(1, 4):
                rows = _page(f"https://{host}/jobs", q=role, page=n).select("li.job-row")
                for r in rows:
                    a, meta = r.select_one("a.job-row__title"), [_text(s) for s in r.select(".job-row__meta > span")]
                    company, *meta = [m for m in meta if m != "Actively hiring"]
                    out.append(job(title=_text(a), url=f"https://{host}{a['href']}", company=company, location=meta[0] if meta else "",
                                   posted=ago(next((m for m in meta if m.startswith("Posted")), "")),
                                   **pay(" ".join(m for m in meta[1:] if not m.startswith("Posted"))))
                               | {"note": _visa(_text(r.select_one(".job-badges")))})
                if len(rows) < 20:
                    break
        return out
    return read


def _visa(text: str) -> str:
    m = re.search(r"(may offer |no )?visa sponsorship|apply from abroad|relocation support|(japan )?residents only", text, re.I)
    return m[0].lower() if m else ""


def europe_visa_jobs(q, want):
    out = []
    for c in want:
        for role in q["roles"]:
            for j in _get("https://europevisajobs.com/api/jobs", country=c.lower(), q=role, limit=200).json()["jobs"]:
                stated = j.get("sponsorship_evidence_type") == "posting_text"
                out.append(job(title=j["title"], company=j["company"], location=f"{j.get('city') or ''}, {j['country']}".strip(", "),
                               url=j.get("apply_url") or j["page_url"], posted=j.get("posted_date"))
                           | {"note": "ad mentions visa sponsorship" if stated else "employer is a registered visa sponsor"})
    return out


def first_seen(q, want):
    from finder import COUNTRIES
    out = []
    for c in want:
        def parse(page, name=COUNTRIES[c]["name"]):
            rows = []
            for r in page.select("li[data-row]"):
                a, place = r.select_one("a[data-title]"), r.select_one("span[title]")
                tags = [_text(s) for s in r.select("p:not(:has(a)) span")]
                rows.append(job(title=_text(a), url="https://firstseen.eu" + a["href"], company=_text(r.select_one("a[href^='/companies/']")),
                                location=f"{_text(place)}, {name}".strip(", "), posted=(r.time or {}).get("datetime", "")[:10] or None,
                                **pay(next((t for t in tags if re.search(r"\d", t)), ""))) | {"note": _visa(" ".join(tags))})
            return rows
        out += _recent(q, f"https://firstseen.eu/english-speaking-jobs/{c.lower()}", parse)
    return out


def arbeidsplassen(q, want):
    out = []
    for role in q["roles"]:
        for h in _get("https://arbeidsplassen.nav.no/stillinger/api/search", q=role, size=100).json()["hits"]["hits"]:
            j = h["_source"]
            city = next((p["city"] or p["municipal"] or "" for p in j.get("locationList") or [] if p.get("country") == "NORGE"), "")
            out.append(job(title=j["title"].replace("\\", ""), company=j.get("businessName"), location=f"{city.title()}, Norway".strip(", "),
                           url=f"https://arbeidsplassen.nav.no/stillinger/stilling/{j['uuid']}", posted=j["published"][:10]))
    return out


def _yen(tags: str) -> dict:
    m = re.search(r"¥[\d.]+M(?: ~ ¥[\d.]+M)?", tags)
    return pay(m[0]) if m else {}


def tokyo_dev(q, want):
    page = _page("https://www.tokyodev.com/jobs")
    names = {a["href"]: _text(a) for a in page.select("a[href^='/companies/']") if _text(a) and "/jobs/" not in a["href"]}
    out = []
    for a in page.select("a.font-bold[href*='/jobs/'][href^='/companies/']"):
        company, tags = a["href"].split("/jobs/")[0], _text(a.find_parent("div").find_next_sibling("div"))
        out.append(job(title=_text(a), company=names.get(company) or company.rsplit("/", 1)[-1], location="Japan",
                       url="https://www.tokyodev.com" + a["href"], **_yen(tags)) | {"note": _visa(tags)})
    return out


def japan_dev(q, want):
    base, out = "https://japan-dev.com", []
    first = _page(base + "/jobs")  # shows 60 of all jobs; the topic pages hold the rest
    have = set(re.findall(r"\w+", " ".join(q["roles"]).lower().replace("machine learning", "ml")))
    topics = {a["href"] for a in first.select("a[href$='-jobs-in-japan']") if set(a["href"][1:].removesuffix("-jobs-in-japan").split("-")) <= have}
    for page in [first, *(_page(base + t) for t in sorted(topics))]:
        for r in page.select("li.job-item"):
            a, tags = r.select_one("a.job-item__title"), _text(r.select_one(".job-top-tag-list"))
            out.append(job(title=_text(a), url=base + a["href"], company=_text(r.select_one(".job-item__contract-type")).split("・")[0],
                           location=f"{_text(r.select_one('.job__tag-desc'))}, Japan".strip(", "), **_yen(tags)) | {"note": _visa(tags)})
    return out


def dev_korea(q, want):
    out = []
    for p in _page("https://dev-korea.com/jobs").select("a[href^='/jobs/'] > p"):
        card = p.find_parent("li")
        where = next((_text(x) for x in card.select("p") if "•" in _text(x)), "")
        out.append(job(title=_text(p), url="https://dev-korea.com" + p.parent["href"], company=_text(card.select_one("a[href^='/companies/'] > p")),
                       location=f"{where.split('•')[0].strip()}, South Korea".strip(", ")) |
                   {"note": ", ".join(t for li in card.select("ul li") if re.search("visa|korean:", t := _text(li).lower()))})
    return out


def startup_jobs_nz(q, want):
    def parse(page):
        rows = []
        for a in page.select("a.job-card"):
            meta = [_text(li) for li in a.select("li")]
            day = next((m.removeprefix("Posted ") for m in meta if m.startswith("Posted ")), "")
            rows.append(job(title=_text(a.select_one(".job-card-title")), company=_text(a.select_one(".job-card-company")),
                            url="https://www.startupjobs.nz" + a["href"], location=next((m for m in meta if "New Zealand" in m), "New Zealand"),
                            posted=datetime.strptime(day, "%d %b %Y").date().isoformat() if day else None))
        return rows
    return _recent(q, "https://www.startupjobs.nz/jobs", parse)


def dev_jobs_at(q, want):
    out = []
    for role in q["roles"]:
        try:
            page = _page(f"https://en.devjobs.at/jobs/{slug(role)}")
        except requests.HTTPError as e:
            if e.response.status_code == 404:  # it has no page for this role
                continue
            raise
        for a in page.select("a[href^='/job/']"):
            card = a.find_parent(attrs={"data-slot": "list-item"}) or a.find_parent("li") or a.find_parent("article")
            meta = _text(card and card.select_one("[data-slot=list-item-meta]")).split("·")
            out.append(job(title=_text(a), url="https://en.devjobs.at" + a["href"], company=meta[0].strip(), location=f"{meta[-1].strip()}, Austria",
                           **pay(next((_text(li) for li in card.select("[data-slot=fact-line] li") if "€" in _text(li)), "") if card else "")))
    return out


def tecnoempleo(q, want):
    out = []
    for role in q["roles"]:
        for n in (1, 2):
            links = _page("https://www.tecnoempleo.com/ofertas-trabajo/", te=role, pagina=n).select("h3 a.text-cyan-700")
            for a in links:
                box = a.find_parent("div")
                where = _text(box.select_one("span.d-lg-none"))  # "Madrid (Híbrido) - 28/12/2026"
                day = re.search(r"(\d\d)/(\d\d)/(\d{4})", where)
                out.append(job(title=_text(a), url=a["href"], company=_text(box.select_one("a.link-muted")), location=f"{re.split(r' [(-]', where)[0]}, Spain",
                               remote="100% remoto" in where.lower(), posted=f"{day[3]}-{day[2]}-{day[1]}" if day else None))
            if len(links) < 30:
                break
    return out


def berlin_startup_jobs(q, want):
    out = []
    for role in q["roles"]:
        for i in ElementTree.fromstring(_get("https://berlinstartupjobs.com/", s=role, feed="rss2").content).iter("item"):
            title, _, company = html.unescape(i.findtext("title", "")).rpartition(" // ")
            out.append(job(title=title, company=company, url=i.findtext("link"), location="Berlin, Germany",
                           posted=parsedate_to_datetime(i.findtext("pubDate")).date().isoformat()))
    return out


def y_combinator(q, want):
    def props(path):
        return json.loads(_page("https://www.ycombinator.com/jobs" + path).select_one("[data-page]")["data-page"])["props"]
    first = props("/role/software-engineer")
    lists = [first["jobPostings"]] + [props(f"/role/{r['slug']}")["jobPostings"] for r in first["jobRoles"] if r["slug"] != "software-engineer"]
    if "IN" in want:
        lists.append(props("/location/india")["jobPostings"])
    return [job(title=j["title"], company=j["companyName"], url="https://www.ycombinator.com" + j["url"], location=j.get("location"),
                posted=ago(j.get("createdAt") or ""), **pay(j.get("salaryRange") or ""),
                experience_text=f"{j['minExperience']} experience" if re.search(r"\d", j.get("minExperience") or "") else "")
            | {"note": f"visa: {j['visa']}" if j.get("visa") else ""} for rows in lists for j in rows]


def hacker_news(q, want=()):
    """This month's "Who is hiring?" thread. Posts look like "Acme | AI Engineer | Berlin or Remote (EU) | acme.com", then free text."""
    from finder import locate, words
    api, out = "https://hn.algolia.com/api/v1", []
    stories = _get(f"{api}/search_by_date", tags="story,author_whoishiring", hitsPerPage=10).json()["hits"]
    thread = next(s for s in stories if "who is hiring" in s["title"].lower())
    month = re.search(r"\((.+)\)", thread["title"])[1]
    for c in _get(f"{api}/items/{thread['objectID']}").json()["children"]:
        text = BeautifulSoup((c.get("text") or "").replace("<p>", "\n"), "html.parser").get_text()
        header, _, body = text.strip().partition("\n")
        company, *parts = [p.strip() for p in header.split("|")]
        lines = parts + [s.strip(" -*•\t") for s in re.split(r"[\n•;]", body) if len(s) < 90]
        title = next((s for s in lines if any(words(r) <= words(s) for r in q["roles"])), None)
        if not title or not parts:
            continue
        places = [p for p in parts if p != title and (re.search(r"\bremote\b", p, re.I) or any(locate(p)))]
        # No date: a thread stays current all month, and the age filter would drop every post once the month is half over.
        out.append(job(title=title[:120], company=re.sub(r"\s*\(.*", "", company)[:80], location=" / ".join(places), description=text,
                       url=f"https://news.ycombinator.com/item?id={c['id']}") | {"note": f"{month} hiring thread"})
    return out


def top_gen_ai_jobs(q, want):
    def parse(page):
        rows = []
        for r in page.select("tr:has(td)"):
            company, about, place, years, _, mode, salary, skills, *_ = r.select("td")
            rows.append(job(title=_text(about.select_one("div > div")), url="https://www.topgenaijobs.com" + r.select_one("a[href^='/jobs/']")["href"], company=_text(company),
                            location=f"{place.get_text('|').split('|')[0].strip()}, India", remote=_text(mode) == "Remote", posted=ago(_text(about)),
                            experience_text=_text(years).replace("Fresher", "0-1 years") + " experience", salary_text="" if "Estimated" in _text(salary) else _text(salary),  # most of the pay is the site's own guess
                            description=f"Skills: {_text(skills)}"))
        return rows
    return _recent(q, "https://www.topgenaijobs.com/jobs/location/india", parse, 25)


# ---------------- recruiters who publish the jobs they fill ----------------

def clanx(q, want):
    # The date is only a note: a recruiter lists a job for as long as it is open, and the age filter would drop it.
    return [job(title=o["title"], company="Company not stated (via ClanX)", location=f"Remote, {o['country']}" if o["remote"] else o["location"], remote=o["remote"], url=o["careers_url"],
                description=_text(BeautifulSoup(f"{o['description']} {o['requirements']}", "html.parser"))) | {"note": f"open since {(day := date.fromisoformat(o['published_at'][:10])).day} {day:%b}"}
            for o in _get("https://jobs.clanx.ai/api/offers").json()["offers"]]


def code_round(q, want):
    """The list it makes for programs has only the titles. The rest comes from /api/, which its robots.txt closes."""
    found = re.findall(r"^- \[(.+?)\]\((https://candidate\.coderound\.tech/jobs/[\w-]+)\)", _get("https://candidate.coderound.tech/llms.txt").text, re.M)
    return [job(title=title, url=url, company="Company not stated (via CodeRound)") | {"note": "the job page names the company, the pay and the years they ask for"} for title, url in found]


# Recruiters that a job seeker can join. All were looked at in December 2026: the link works, and none says that you have to pay.
AGENCIES = {"IN": [
    ("CodeRound AI", "https://candidate.coderound.tech/apply", "AI startups. The jobs show the pay, and most ask for 3 years or more"),
    ("Enter", "https://enter.careers/opportunities", "Startups, most of them in Bengaluru"),
    ("Recrew AI", "https://talent.recrew.ai/careers/", "Engineering, sales and marketing. Nearly all jobs are on-site"),
    ("ClanX", "https://www.clanx.ai/join-clanx", "Startups. Most jobs ask for 3 years or more"),
    ("Weekday", "https://www.weekday.works/jobs/remote-ai-jobs", "A very long list. Some jobs on it are closed already"),
    ("datavruti", "https://www.datavruti.com/apply", "Data and AI. Most jobs ask for 3 years or more"),
    ("HuntingCube", "https://huntingcube.ai/browse/submit-resume", "Takes your resume and calls when something fits"),
    ("Savanna HR", "https://savannahr.com/submit-cv", "All kinds of jobs, only a few in tech")]}


# ---------------- startups that just raised money ----------------

# Only feeds whose terms allow this: a person reads the headlines, and every one links to the article. No country means worldwide.
FEEDS = {"IN": ("The Economic Times", "https://economictimes.indiatimes.com/tech/funding/rssfeeds/78570550.cms"),
         "": ("TechCrunch", "https://techcrunch.com/category/fundraising/feed/")}
_RAISES = re.compile(r"\s(?:has |have |to |is set to |set to |in talks to )?(?:raises?|raised|raising|secures?|secured|bags?|bagged|closes?|nabs?|nabbed|lands?|landed|gets|scores|picks up|pockets|snags)\s(?=.*(?:[$₹€£]|\brs\b|\d ?(?:m|mn|million|cr|crore|bn|billion)\b))", re.I)
_INVESTS = re.compile(r"\sinvests (?:.*?\s)?in\s", re.I)
_WHAT = re.compile(r"^.*\b(?:startup|start-up|platform|brand|firm|company|maker|provider|marketplace|chain|app|developer|manufacturer|lender|lab)\s+(?=[A-Z0-9])|^.*?-(?:backed|based|led|founded)\s+(?=[A-Z0-9])")
_FUND = re.compile(r"\b(fund|funds|vc|capital|ventures|partners|ipo)\b", re.I)


def startup_in(headline: str) -> str:
    """Who raised the money: "Defence tech startup Acme raises $5 million in seed round" is Acme. Empty when nobody did."""
    text = re.sub(r"^\w+: ", "", headline)
    if m := _RAISES.search(text):
        name = text[:m.start()].split(",")[0]
    elif m := _INVESTS.search(text):
        name = re.split(r"\s(?:at|for|to|through|as)\s", text[m.end():])[0].split(",")[0]
    else:
        return ""
    name = _WHAT.sub("", name).strip()
    return "" if _FUND.search(name) or len(name.split()) > 4 else name


def just_raised(want) -> list[dict]:
    """Startups in the news because they raised money, newest first."""
    out, read = [], 0
    for where, (paper, url) in FEEDS.items():
        if where and where not in want:
            continue
        try:
            for i in ElementTree.fromstring(_get(url).content).iter("item"):
                headline = " ".join(html.unescape(i.findtext("title", "")).split())
                if (company := startup_in(headline)) and not re.search(r"\b(fund|corpus)\b", headline, re.I):  # an investor who raised money for a fund hires nobody
                    out.append({"company": company, "headline": headline, "url": i.findtext("link", "").strip(), "paper": paper, "at": parsedate_to_datetime(i.findtext("pubDate")).date().isoformat()})
            read += 1
        except (requests.RequestException, ElementTree.ParseError, TypeError, ValueError):  # the other paper may still answer
            continue
    if not read:
        raise RuntimeError("The news could not be read. Is this computer online?")
    return sorted(out, key=lambda x: x["at"], reverse=True)


# ---------------- official government boards for people coming from abroad ----------------

def eures(q, want):
    """The EU's job portal: vacancies reported by every national employment service, plus Norway, Iceland and Switzerland."""
    url, out = "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search", []
    period = next((p for days, p in ((3, "LAST_THREE_DAYS"), (7, "LAST_WEEK"), (31, "LAST_MONTH")) if q["days"] <= days), None)
    empty = dict.fromkeys(("occupationUris", "skillUris", "requiredExperienceCodes", "positionScheduleCodes", "sectorCodes", "euresFlagCodes",
                           "educationAndQualificationLevelCodes", "positionOfferingCodes", "otherBenefitsCodes", "requiredLanguages"), [])
    from finder import COUNTRIES
    for c in want:
        for role in q["roles"]:
            for n in (1, 2):  # it matches any word of the role, best match first
                body = empty | {"resultsPerPage": 50, "page": n, "sortSearch": "BEST_MATCH", "publicationPeriod": period, "minNumberPost": None,
                                "keywords": [{"keyword": role, "specificSearchCode": "TITLE"}], "sessionId": "jobfinder", "requestLanguage": "en",
                                "locationCodes": ["el" if c == "GR" else c.lower()]}
                for attempt in range(5):  # it answers 400 RESOURCE_UNAVAILABLE now and then, also to its own page
                    time.sleep(1)
                    r = requests.post(url, json=body, timeout=40)
                    if r.status_code != 400:
                        break
                r.raise_for_status()
                rows = r.json()["jvs"]
                for j in rows:
                    text = BeautifulSoup(j.get("description") or "", "html.parser").get_text(" ")
                    out.append(job(title=j["title"], company=(j.get("employer") or {}).get("name"), location=COUNTRIES[c]["name"], description=text,
                                   url=f"https://europa.eu/eures/portal/jv-se/jv-details/{j['id']}?lang=en",
                                   posted=date.fromtimestamp(j["creationDate"] / 1000).isoformat() if j.get("creationDate") else None)
                               | {"note": "employer recruits from other countries" if j.get("euresFlag") else ""})
                if len(rows) < 50:
                    break
    return out


def work_in_sweden(q, want):
    out = []
    for a in _page("https://jobs.workinsweden.com/jobs/", shown=5000).select("a[data-job-card]"):  # the whole board in one page
        meta = [_text(s) for s in a.find_parent("h3").parent.find_next_sibling("div").select("span") if _text(s)]
        out.append(job(title=_text(a), url=a["href"], company=meta[0] if meta else "",
                       location=f"{meta[1]}, Sweden" if len(meta) > 1 and not meta[1].startswith("Closes") else "Sweden")
                   | {"note": "in English, no Swedish needed"})
    return out


def work_in_finland(q, want):
    out, n = [], 1
    while True:
        d = _get("https://www.workinfinland.com/api/jobs/", limit=100, page=n).json()
        out += [job(title=j["title"], url=j["externalUrl"], company=j["employer"]["name"], location=f"{j['employer'].get('city') or ''}, Finland".strip(", "))
                | {"note": "English-speaking job"} for j in d["jobs"]]
        if n >= d["totalPages"]:
            return out
        n += 1


def work_in_estonia(q, want):
    out, n = [], 1
    while n:
        time.sleep(1)
        r = requests.post("https://workinestonia.com/wp-admin/admin-ajax.php", data={"action": "filter_job_offers", "paged": n}, timeout=30)
        r.raise_for_status()
        d = r.json()
        out += [job(title=_text(c.select_one(".card-job__slide-title")), company=_text(c.select_one(".card-job__company")), location="Estonia",
                    url=c.select_one("a.card-job__link")["href"]) for c in BeautifulSoup(d["html"], "html.parser").select(".card-job")]
        n = d.get("paged")  # the next page, false after the last
    return out


def work_in_lithuania(q, want):
    out, n = [], 1
    while True:
        d = _get("https://jobs.workinlithuania.com/api/job-offers", page=n).json()
        # Lithuanian ads state pay before or after tax without saying which here, so it is shown but not used as a filter.
        out += [job(title=j["name"], url=j["slug"], company=(j.get("company") or {}).get("name"), location=f"{j.get('location') or ''}, Lithuania".strip(", "),
                    posted=ago(j.get("added_at") or "")) | {"note": f"EUR {j['salary']} a month, tax not stated" if j.get("salary") else ""} for j in d["data"]]
        if n >= d["meta"]["last_page"]:
            return out
        n += 1


def job_bank_abroad(q, want):
    """Canada's Job Bank, only employers who are recruiting people from outside Canada."""
    out = []
    for role in q["roles"]:
        time.sleep(4)  # its robots.txt asks for 5 seconds between requests
        for a in _page("https://www.jobbank.gc.ca/jobsearch/jobsearch", searchstring=role, fsrc=32, sort="D").select("article"):
            link, wage = a.select_one("a[href*='/jobposting']"), re.search(r"\$[\d,.]+(?: to \$[\d,.]+)? \w+", _text(a.select_one("li.salary")))
            per = wage[0].replace("$", "").replace("hourly", "a hour").replace("weekly", "a week").replace("monthly", "a month") if wage else ""
            out.append(job(title=_text(a.select_one(".noctitle")), company=_text(a.select_one("li.business")),
                           location=_text(a.select_one("li.location")).removeprefix("Location ") + ", Canada",
                           url="https://www.jobbank.gc.ca" + link["href"].split(";")[0].split("?")[0], **pay(f"CAD {per}" if per else ""),
                           posted=datetime.strptime(_text(a.select_one("li.date")), "%B %d, %Y").date().isoformat())
                       | {"note": "employer recruits from outside Canada"})
    return out


READERS = {  # name: (countries, reader)
    "EURES (EU job portal)": (EU, eures),
    "Work in Sweden": ({"SE"}, work_in_sweden),
    "Work in Finland": ({"FI"}, work_in_finland),
    "Work in Estonia": ({"EE"}, work_in_estonia),
    "Work in Lithuania": ({"LT"}, work_in_lithuania),
    "Job Bank Canada (hires from abroad)": ({"CA"}, job_bank_abroad),
    "EuropeVisaJobs": ({"GB", "DE", "NL", "ES", "FR", "CH", "IE", "IT", "DK"}, europe_visa_jobs),
    "FirstSeen": (EU, first_seen),
    "Y Combinator": ({"US", "IN"}, y_combinator),
    "TopGenAIJobs": ({"IN"}, top_gen_ai_jobs),
    "ClanX (recruiter)": ({"IN"}, clanx),
    "CodeRound (recruiter)": ({"IN"}, code_round),
    "Gulf Dev Jobs": ({"AE", "SA", "QA", "KW", "OM", "BH"}, dev_jobs("gulfdevjobs.com")),
    "Germany Dev Jobs": ({"DE", "AT"}, dev_jobs("germanydevjobs.com")),
    "France Dev Jobs": ({"FR"}, dev_jobs("francedevjobs.com")),
    "Spain Dev Jobs": ({"ES"}, dev_jobs("spain-devjobs.com")),
    "Poland Dev Jobs": ({"PL"}, dev_jobs("poland-devjobs.com")),
    "Berlin Startup Jobs": ({"DE"}, berlin_startup_jobs),
    "DevJobs.at": ({"AT"}, dev_jobs_at),
    "Tecnoempleo": ({"ES"}, tecnoempleo),
    "Arbeidsplassen": ({"NO"}, arbeidsplassen),
    "TokyoDev": ({"JP"}, tokyo_dev),
    "Japan Dev": ({"JP"}, japan_dev),
    "Dev Korea": ({"KR"}, dev_korea),
    "Startup Jobs NZ": ({"NZ"}, startup_jobs_nz),
}

LINKS = {  # {role} is replaced by the first role, as in "ai-engineer"
    "IN": {"Instahyre": "https://www.instahyre.com/", "Cutshort": "https://cutshort.io/", "Hirist": "https://www.hirist.tech/k/{role}-jobs"},
    "AU": {"SEEK": "https://au.seek.com/{role}-jobs"},
    "NZ": {"SEEK": "https://nz.seek.com/{role}-jobs"},
    "SG": {"JobStreet": "https://sg.jobstreet.com/{role}-jobs", "NodeFlair": "https://nodeflair.com/jobs", "Glints": "https://glints.com/sg"},
    "MY": {"JobStreet": "https://my.jobstreet.com/{role}-jobs"},
    "HK": {"talent.gov.hk": "https://www.talent.gov.hk/home?lang=en_US", "JobsDB": "https://hk.jobsdb.com/{role}-jobs"},
    "AE": {"Bayt": "https://www.bayt.com/en/uae/jobs/{role}-jobs/", "GulfTalent": "https://www.gulftalent.com/", "Naukrigulf": "https://www.naukrigulf.com/"},
    "SA": {"Bayt": "https://www.bayt.com/en/saudi-arabia/jobs/{role}-jobs/", "careers.sa": "https://www.careers.sa/en/lists/tech"},
    "QA": {"Bayt": "https://www.bayt.com/en/qatar/jobs/{role}-jobs/", "GulfTalent": "https://www.gulftalent.com/"},
    "IE": {"IrishJobs": "https://www.irishjobs.ie/", "JoinUs.ie": "https://joinus.ie/"},
    "GB": {"Reed": "https://www.reed.co.uk/jobs/{role}-jobs", "TechnoJobs": "https://technojobs.co.uk/"},
    "NL": {"Welcome to NL": "https://www.welcome-to-nl.nl/jobs/", "Magnet.me": "https://www.magnet.me/"},
    "DE": {"GermanTechJobs": "https://germantechjobs.de/", "StepStone": "https://www.stepstone.de/"},
    "CH": {"Job-Room": "https://www.job-room.ch/job-search", "SwissDevJobs": "https://swissdevjobs.ch/", "itboard.ch": "https://www.itboard.ch/", "jobs.ch": "https://www.jobs.ch/"},
    "FR": {"Free-Work": "https://www.free-work.com/"},
    "AT": {"Work in Austria": "https://www.workinaustria.com/en/employees/jobs", "karriere.at": "https://www.karriere.at/"},
    "DK": {"Work in Denmark": "https://www.workindenmark.dk/"},
    "FI": {"Duunitori": "https://duunitori.fi/", "Jobs in Finland": "https://jobsinfinland.fi/"},
    "NO": {"FINN": "https://www.finn.no/job"},
    "EE": {"CV Keskus": "https://www.cvkeskus.ee/landing/it"},
    "CZ": {"Jobs.cz": "https://www.jobs.cz/", "StartupJobs.cz": "https://www.startupjobs.cz/"},
    "IT": {"Startup Jobs Italy": "https://startupjobsitaly.com/"},
    "LU": {"Work in Luxembourg": "https://jobs.workinluxembourg.com/offers", "Silicon Luxembourg": "https://www.siliconluxembourg.lu/jobs/"},
    "CA": {"StartupsNorth": "https://startupsnorth.ca/"},
    "KR": {"Wanted": "https://www.wanted.co.kr/", "KOWORK": "https://kowork.kr/en"},
    "TW": {"Talent Taiwan": "https://jobs.talent.nat.gov.tw/en", "Cake": "https://www.cake.me/", "104": "https://www.104.com.tw/"},
    "IL": {"DevJobs": "https://www.devjobs.co.il/", "AllJobs": "https://www.alljobs.co.il/"},
}

_EU_GUIDE = "https://home-affairs.ec.europa.eu/policies/migration-and-asylum/eu-immigration-portal_en"
GUIDES = dict.fromkeys(EU, _EU_GUIDE) | {  # each government's own page on working there: visas, permits, salary rules
    "SE": "https://sweden.se/work-in-sweden",
    "FI": "https://www.workinfinland.com/en/",
    "DK": "https://www.workindenmark.dk/",
    "NO": "https://www.udi.no/en/want-to-apply/work-immigration/",
    "EE": "https://workinestonia.com/",
    "LT": "https://workinlithuania.com/",
    "LV": "https://www.nva.gov.lv/en/employment-third-country-nationals-latvia",
    "DE": "https://www.make-it-in-germany.com/en/",
    "AT": "https://www.workinaustria.com/en/employees/",
    "CH": "https://www.sem.admin.ch/en/non-eu-efta-nationals",
    "NL": "https://www.welcome-to-nl.nl/",
    "BE": "https://www.vlaanderen.be/en/your-future-in-flanders/working-in-flanders-as-a-foreigner",
    "LU": "https://workinluxembourg.com/",
    "FR": "https://lafrenchtech.gouv.fr/en/come-work-in-france/",
    "ES": "https://one.gob.es/en/procedures/application-residence-highly-qualified-professionals",
    "PT": "https://www.iapmei.pt/pt/paginas/tech-visa-en/",
    "CZ": "https://workinczechia.gov.cz/",
    "IE": "https://enterprise.gov.ie/en/what-we-do/workplace-and-skills/employment-permits/",
    "GB": "https://www.gov.uk/browse/visas-immigration/work-visas",
    "US": "https://www.uscis.gov/working-in-the-united-states",
    "CA": "https://www.jobbank.gc.ca/findajob/foreign-candidates",
    "AU": "https://immi.homeaffairs.gov.au/visas/working-in-australia",
    "NZ": "https://www.immigration.govt.nz/work/finding-work-in-new-zealand/how-to-find-a-job-in-new-zealand/",
    "SG": "https://www.mom.gov.sg/passes-and-permits/employment-pass",
    "JP": "https://www.jetro.go.jp/en/hrportal/",
    "KR": "https://www.kotra.or.kr/gtc_eng/index.do",
    "TW": "https://jobs.talent.nat.gov.tw/en",
    "HK": "https://www.talent.gov.hk/home?lang=en_US",
    "MY": "https://esd.imi.gov.my/portal/expatriates/myxpats/",
    "AE": "https://u.ae/en/information-and-services/visa-and-emirates-id/residence-visas",
    "SA": "https://pr.gov.sa/pr/en",
    "IN": "https://www.ncs.gov.in/",
}
