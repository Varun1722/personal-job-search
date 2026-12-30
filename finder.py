"""One job search across many sites, with one set of filters.

Fetching is reused: vendor/jobber reads LinkedIn (logged-out browser), Indeed and Naukri;
vendor/career-ops reads the startup, remote, country and company boards (through boards.mjs).
countries.py reads the country sites career-ops does not cover.
No site account is ever used.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

import geonamescache
import nodejs_wheel
import requests

import countries as sites
import mail
from store import DATA

HERE = Path(__file__).parent
CAREER_OPS = HERE / "vendor" / "career-ops"
NODE = Path(nodejs_wheel.__file__).parent / ("node.exe" if os.name == "nt" else "bin/node")
os.environ.setdefault("JOBBER_DATA", str(DATA))  # where jobber keeps its guest browser profile
os.environ.setdefault("PLAYWRIGHT_NODEJS_PATH", str(NODE))  # its own copy does not start on a bare Linux computer
import filters  # noqa: E402  (jobber)
import linkedin_browser  # noqa: E402  (jobber)
import sources as jobber  # noqa: E402  (jobber)

SOURCES = {
    "linkedin": "LinkedIn",
    "indeed": "Indeed",
    "naukri": "Naukri (India)",
    "startups": "Startup boards: Wellfound, Hacker News, and the boards of investors like a16z, Sequoia, Lightspeed and Peak XV",
    "remote": "Remote boards: Himalayas, Remotive, RemoteOK, Jobicy, We Work Remotely, Working Nomads",
    "local": "Job sites of the countries you pick",
    "companies": "Company career pages (the list in companies.json)",
    "fair": "Companies without a broken hiring process: no whiteboard or LeetCode tests",
    "mail": "Job emails in your Gmail: alerts that LinkedIn, Naukri, Indeed and others send you (needs Gmail in Settings)",
    "catalogue": "career-ops catalogue: open jobs on the career sites of 87,000 companies. Your job titles and countries go to its server",
    "google": "Google Jobs (needs a SerpApi key)",
    "exa": "Exa web search: companies' own job pages (needs an Exa key)",
    "adzuna": "Adzuna (needs a key)",
}


def site_name(source: str) -> str:
    return SOURCES.get(source, source).split(":")[0].split(" (")[0]


# ---------------- places ----------------

_geo = geonamescache.GeonamesCache()
COUNTRIES = _geo.get_countries()  # ISO code -> record
COUNTRIES["NL"]["name"] = "Netherlands"  # listed as "The Netherlands", which Indeed does not accept
CURRENCIES = sorted({c["currencycode"] for c in COUNTRIES.values()} - {""})
_BY_NAME = {c["name"].lower(): iso for iso, c in COUNTRIES.items()} | {
    "usa": "US", "us": "US", "u.s.": "US", "u.s.a.": "US", "united states of america": "US", "uk": "GB", "u.k.": "GB",
    "england": "GB", "scotland": "GB", "wales": "GB", "northern ireland": "GB", "great britain": "GB", "uae": "AE",
    "korea": "KR", "republic of korea": "KR", "holland": "NL", "the netherlands": "NL", "czech republic": "CZ",
    "deutschland": "DE", "viet nam": "VN", "bharat": "IN"}
_BY_ISO3 = {c["iso3"]: iso for iso, c in COUNTRIES.items()}


def country_code(name: str) -> str:
    """"India", "uk" or "de" -> ISO code. clean() reports what is still unknown."""
    return _BY_NAME.get(name.lower(), name.upper())


_US = _geo.get_us_states()
_US_NAMES = {s["name"].lower() for s in _US.values()} - {"georgia"}
_CA = {"ON", "BC", "QC", "AB", "MB", "SK", "NS", "NB", "NL", "PE"}
_REGIONS = {"europe": {"EU"}, "eu": {"EU"}, "european union": {"EU"}, "emea": {"EU", "AF"}, "asia": {"AS"},
            "apac": {"AS", "OC"}, "asia pacific": {"AS", "OC"}, "latam": {"SA"}, "latin america": {"SA"},
            "north america": {"NA"}, "south america": {"SA"}, "americas": {"NA", "SA"}, "africa": {"AF"}}
_WORLD = {"worldwide", "anywhere", "global", "globally", "anywhere in the world", "international"}
_CITIES: dict[str, list[dict]] = {}
_ALT: dict[str, list[dict]] = {}
for _c in _geo.get_cities().values():
    _CITIES.setdefault(_c["name"].lower(), []).append(_c)
    for _a in _c["alternatenames"]:
        if len(_a) > 3 and _a.isascii():
            _ALT.setdefault(_a.lower(), []).append(_c)
for _index in (_CITIES, _ALT):
    for _v in _index.values():
        _v.sort(key=lambda c: -c["population"])


def _cities(name: str) -> list[dict]:
    return _CITIES.get(name) or _ALT.get(name) or []


def locate(text: str) -> tuple[set[str], list[list[dict]], set[str], bool]:
    """Location text -> (country codes named, possible cities per place name, continents named, says worldwide)."""
    countries, cities, regions, world = set(), [], set(), False
    for place in re.split(r"[;/\n]", text or ""):  # "Berlin, Germany; Pune" is two places
        c, t, r, w = _locate_one(place)
        countries, cities, regions, world = countries | c, cities + t, regions | r, world or w
    return countries, cities, regions, world


def _locate_one(text: str) -> tuple[set[str], list[list[dict]], set[str], bool]:
    raw = [re.sub(r"\b(remote|hybrid|on-?site|in-?office|only|greater|area|metropolitan|region|urban|based)\b|:", " ", p, flags=re.I)
           for p in re.split(r"[,|·•()\[\]]|\s[-–—]\s|\s(?:or|and)\s", text, flags=re.I)]
    raw = [" ".join(p.split()).strip(" -–—") for p in raw]
    countries, cities, regions, world, codes = set(), [], set(), False, []
    for p in filter(None, raw):
        low = p.lower()
        if low in _BY_NAME:
            countries.add(_BY_NAME[low])
        elif p in _BY_ISO3:
            countries.add(_BY_ISO3[p])
        elif low in _WORLD:
            world = True
        elif low in _REGIONS:
            regions |= _REGIONS[low]
        elif re.fullmatch(r"[A-Z]{2}", p):
            codes.append(p)
        elif _cities(low):
            cities.append(_cities(low))
        elif low in _US_NAMES:
            countries.add("US")
    if not countries:  # "Hyderabad, IN" is India, "Bloomington, IN" is Indiana
        for code in codes:
            if any(c["countrycode"] == code for options in cities for c in options):
                countries.add(code)
            elif code in _US:
                countries.add("US")
            elif code in _CA:
                countries.add("CA")
            elif code in COUNTRIES:
                countries.add(code)
    if not countries:
        countries = {options[0]["countrycode"] for options in cities}
    return countries, cities, regions, world


def place_ok(j: dict, q: dict) -> tuple[bool, str]:
    """Whether the job's location fits the search, and what to double-check."""
    loc = j.get("location") or ""
    wanted = set(q["countries"])
    countries, cities, regions, world = locate(loc)
    if j.get("remote") or re.search(r"\bremote\b|work from home|\bwfh\b", loc, re.I):
        if not q["remote"]:
            return False, ""
        if not wanted or world or countries & wanted:
            return True, ""
        if countries:
            return False, ""
        if regions:
            return bool(regions & {COUNTRIES[c]["continentcode"] for c in wanted}), "remote region: check your country is eligible"
        return True, "remote: check your country is eligible"
    if not wanted:  # remote-only search
        return False, ""
    if not countries:
        return not regions, "location unclear"
    if not countries & wanted:
        return False, ""
    if q["cities"]:
        ids, names = set(), set()
        for name in q["cities"]:
            names.add(name)
            for c in _cities(name.lower()):
                if c["countrycode"] in wanted:
                    ids.add(c["geonameid"])
                    names |= {c["name"], *(a for a in c["alternatenames"] if len(a) > 3 and a.isascii())}
        if any(c["geonameid"] in ids for options in cities for c in options) or filters._has(loc, names):
            return True, ""
        return not cities, "city not stated"
    return True, ""


# ---------------- titles ----------------

_SAME = [(r"machine[\s-]learning", "ml"), (r"artificial intelligence", "ai"), (r"generative ai|gen[\s-]?ai", "gen ai"),
         (r"large language models?", "llm"), (r"software development engineer|\bsde\b|\bswe\b", "software engineer"),
         (r"front[\s-]end", "frontend"), (r"back[\s-]end", "backend"), (r"full[\s-]stack", "fullstack"),
         # Job titles on the national boards are often in the local language.
         (r"\b(developers?|entwickler(in)?|utvikler|utvecklare|udvikler|développeur|desarrollador|desenvolvedor|programador|programista|"
          r"ingenieur(in)?|ingénieure?|ingeniero|engenheiro|ingeniør|ingenjör|inżynier)\b", "engineer"),
         (r"\b(ki|ia)\b", "ai")]


def words(title: str) -> set[str]:
    t = title.lower()
    for pattern, same in _SAME:
        t = re.sub(pattern, same, t)
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"\.net|[^\W_]+[+#]*", t)}


def title_ok(title: str, q: dict) -> bool:
    have = words(title)
    return any(words(r) <= have for r in q["roles"]) and not (q["exclude"] and filters._has(title, q["exclude"]))


# ---------------- one job against the search ----------------

# jobber reads "5+ years of experience" and "5-8 years". Ads also write "Experience: 5+ years", "Years of experience: 5-8" and "5+ years of hands-on software engineering experience".
_YEARS = [re.compile(p, re.I) for p in (
    r"\bexp(?:erience|\.)?(?: (?:required|needed|level|range))?\s*[:–—-]?\s*(\d{1,2})()\s*\+?\s*(?:years?|yrs?)\b",
    r"\b(?:years? of experience|experience \((?:in )?(?:years?|yrs?)\))(?: required| needed)?\s*[:–—-]\s*(\d{1,2})(?:\s*(?:-|–|to)\s*(\d{1,2}))?",
    r"\b(\d{1,2})()\s*\+?\s*(?:years?|yrs?)\b[^.\n]{0,60}?\bexperience\b")]


def years_asked(j: dict) -> tuple[int | None, int | None]:
    """(least, most) years of experience the ad asks for."""
    lo, hi = filters.experience_range(j)
    text = f"{j['experience_text']}\n{(j.get('description') or '')[:3000]}"
    if lo is None and (m := next((m for p in _YEARS if (m := p.search(text)) and int(m[1]) <= 20), None)):
        lo, hi = int(m[1]), int(m[2]) if m[2] else None
    return lo, hi


def judge(j: dict, q: dict, cfg: dict) -> dict | None:
    """The job as a result row, or None when it does not fit. What is not stated is kept and noted."""
    title, url = j.get("title"), j.get("url")
    if not isinstance(title, str) or not str(url or "").startswith(("http://", "https://")) or not title_ok(title, q):
        return None
    ok, check = place_ok(j, q)
    if not ok:
        return None
    if j.get("posted") and (date.today() - date.fromisoformat(j["posted"])).days > q["days"]:
        return None
    notes = [n for n in (check, j.get("note")) if n]
    lo, hi = years_asked({**j, "experience_text": f"{j.get('experience_text') or ''} {title}"})
    if q["years"] is not None and lo is not None:
        if lo > q["years"] + 1 or (hi is not None and hi < q["years"]):
            return None
        if lo > q["years"]:
            notes.append(f"asks {lo}+ years, a stretch")
    pay_lo, pay_hi = filters.salary_lpa(j, cfg)
    if q["min_salary"] and pay_hi is not None and pay_hi < q["min_salary"]:
        return None
    blank = "Not stated" if j.get("description") else "Not checked"  # LinkedIn descriptions are opened only for the newest jobs
    pay = blank
    if pay_hi is not None:
        pay = f"{q['currency']} " + (f"{pay_lo:,.0f} to " if pay_lo and pay_lo != pay_hi else "") + f"{pay_hi:,.0f} a year"
    exp = blank if lo is None else f"{lo}-{hi}" if hi else f"{lo}+"
    company, about = " ".join(str(j.get("company") or "").split()), j.get("description") or ""
    return dict(title=" ".join(title.split()), company=company, location=j.get("location") or
                ("Remote" if j.get("remote") else "Not stated"), pay=pay, experience=exp, posted=j.get("posted"),
                source=j["source"], url=url, notes="; ".join(notes), tip=j.get("note") or "", email=contact(about),
                site=website(company, about), about=about[:3000], confirmed=(lo is not None) + (pay_hi is not None))


NOT_FOR_JOBS = re.compile(r"accommodat|accessib|privacy|gdpr|dpo@|support|no-?reply|example|abuse|fraud|legal|disab", re.I)


def addresses(text: str) -> list[str]:
    """Every email address in a text. Reads "jane [at] acme [dot] com" too."""
    text = re.sub(r"\s*[\[({<]\s*at\s*[\])}>]\s*", "@", text, flags=re.I)
    text = re.sub(r"\s*[\[({<]\s*dot\s*[\])}>]\s*", ".", text, flags=re.I)
    return re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}", text, re.I)


def contact(text: str) -> str:
    """The address an ad gives for applying, if any."""
    return next((a for a in addresses(text) if not NOT_FOR_JOBS.search(a)), "")


_COMMON_ENDING = re.compile(r"(technolog(y|ies)|solutions?|software|systems?|services?|security|labs?|india|global|group|tech|infotech|consulting|digital|studios?|networks?|hq|app|ai)$")


def _core(name: str) -> str:
    """"quokkasolutions" -> "quokka", so that Quokka Solutions is recognised at quokka.com."""
    while len(short := _COMMON_ENDING.sub("", name)) > 4 and short != name:
        name = short
    return name


def website(company: str, text: str) -> str:
    """The company's own website, when the ad names one that carries the company's name."""
    whole = plain(re.sub(r"\(.*?\)", "", company))
    name = _core(whole)
    for host in re.findall(r"(?<![\w.])(?:[\w-]+\.)+(?!js\b|py\b)[a-z]{2,6}\b(?!@)", text) if len(name) > 2 else ():
        labels = host.lower().split(".")
        for i, label in enumerate(labels[:-1]):
            ending, says = labels[i + 1:], re.sub(r"[\W_]", "", label)  # "com" or "co.in". In acme.greenhouse.io the site is not Acme's own
            named = name in (_core(says), _core(re.sub(r"^(use|get|try|join)", "", says))) or whole == plain(".".join(labels[i:]))  # acme.com, getacme.com, or Acme.ai
            if named and (len(ending) == 1 or len(ending) == 2 and max(map(len, ending)) < 4):
                return ".".join(labels[i:])
    return ""


def client_name(company: str) -> str:
    """Who hires: "Acme Pvt. Ltd. (via Some Agency)" is "Acme". Empty when nobody says."""
    return _LEGAL.sub("", re.sub(r"\(via .*?\)|^Company not stated", "", company or "").strip())


def client(company: str) -> str:
    return plain(client_name(company))


def keys(company: str, title: str, url: str) -> set[str]:
    """What makes two listings the same job: the same posting, or the same title at the same company."""
    out = set()
    m = re.search(r"linkedin\.com/jobs/view/(?:[^/?]*-)?(\d{6,})", url or "") or re.search(r"indeed\.com/.*[?&]jk=(\w+)", url or "")
    if m:
        out.add(m.group(1))
    elif url:
        out.add(re.sub(r"([?&])(utm_\w+|ref|source|src)=[^&#]*|#.*$", r"\1", url).rstrip("?&/").lower())
    who, what = client(company), re.sub(r"[\W_]+", "", (title or "").lower())
    if who and what:
        out.add(f"{who}|{what}")
    return out


# ---------------- sources ----------------

_LEGAL = re.compile(r"(?:[\s,.]+(?:inc|llc|ltd|limited|pvt|private|gmbh|ag|ab|oy|oü|as|aps|bv|b\.v|plc|corp|corporation|sa|sas|srl|com))+\.?$", re.I)


def fair_companies(log) -> dict:
    """The "Hiring Without Whiteboards" list: plain company name -> name, careers link and how they interview."""
    try:
        r = requests.get("https://raw.githubusercontent.com/poteto/hiring-without-whiteboards/HEAD/README.md", timeout=30)
        r.raise_for_status()
    except requests.RequestException as e:
        log(f"the Hiring Without Whiteboards list did not load: {type(e).__name__}")
        return {}
    out = {}
    for name, url, rest in re.findall(r"^- \[(.+?)\]\((https?://\S+?)\) \|(.*)$", r.text, re.M):
        how = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", rest.partition("|")[2]).strip()
        out[plain(name)] = {"name": name, "careers_url": url, "how": how}
    return out


def plain(company: str) -> str:
    """"Acme.com, Inc." and "ACME" are the same company."""
    return re.sub(r"[\W_]+", "", _LEGAL.sub("", company.strip()).lower())


def add_process(rows: list[dict], fair: dict) -> None:
    """Note how the company interviews, whichever site the job came from."""
    for r in rows:
        if hit := fair.get(plain(r["company"])):
            how = hit["how"] if len(hit["how"]) <= 200 else hit["how"][:200].rsplit(" ", 1)[0] + "…"
            r["notes"] = "; ".join(filter(None, (r["notes"], "no whiteboard interview" + (f": {how}" if how else ""))))


def exchange_rates(currency: str, log) -> dict:
    try:
        rates = requests.get(f"https://open.er-api.com/v6/latest/{currency}", timeout=15).json()["rates"]
        return {code: 1 / r for code, r in rates.items() if r}
    except (requests.RequestException, KeyError, ValueError):
        log("No exchange rates: pay in other currencies is treated as not stated.")
        return {currency: 1}


def jobber_cfg(q: dict, rates: dict, country: str = "") -> dict:
    names = [COUNTRIES[c]["name"] for c in ([country] if country else q["countries"])]
    spots = [c for c in q["cities"] if not country or any(x["countrycode"] == country for x in _cities(c.lower()))]
    places = spots + (names if q["remote"] or not spots else [])
    return {"search_terms": q["roles"], "derived_queries": q["roles"], "max_age_days": q["days"],
            "recent_hours": min(72, q["days"] * 12), "country": names[0] if len(names) == 1 else "",
            "locations": [{"label": p, "search": p} for p in places],
            # JobSpy cannot combine "remote" with a posting-age limit, so the country search covers remote jobs there.
            "remote": {"enabled": q["remote"] and not country},
            "results_per_query": 80, "linkedin_headless": True, "linkedin_scrolls": 3, "linkedin_max_details": 40,
            "min_salary": q["min_salary"] or 0, "fx_to_home": rates,
            "currency": {"code": q["currency"], "symbol": "", "unit_label": "", "unit_value": 1}}


def jobspy(site: str):
    def fetch(q, ctx, log):
        countries = ["IN"] if site == "naukri" else q["countries"]
        return [j for c in countries for j in jobber.jobspy_sites(jobber_cfg(q, ctx["rates"], c), [site], log)]
    return fetch


def linkedin(q, ctx, log):
    return linkedin_browser.fetch(jobber_cfg(q, ctx["rates"]), ctx["known_urls"], log)


def google(q, ctx, log):
    out = []
    for role in q["roles"]:
        for c in q["countries"] or ["US"]:
            params = {"engine": "google_jobs", "q": role if q["countries"] else f"{role} remote", "gl": c.lower(), "hl": "en",
                      "location": COUNTRIES[c]["name"], "api_key": ctx["keys"]["serpapi_key"]}
            for _ in range(2):  # 10 jobs a page; every page uses one of the 250 free monthly searches
                r = requests.get("https://serpapi.com/search.json", params=params, timeout=60)
                d = r.json()
                if r.status_code != 200:
                    raise RuntimeError(d.get("error", f"HTTP {r.status_code}"))
                for j in d.get("jobs_results", []):
                    ext, links = j.get("detected_extensions") or {}, j.get("apply_options") or []
                    out.append(jobber.job(source=f"Google Jobs: {str(j.get('via') or '').removeprefix('via ')}", title=j.get("title"),
                                          company=j.get("company_name"), location=j.get("location"),
                                          remote=bool(ext.get("work_from_home")), url=links[0]["link"] if links else j.get("share_link"),
                                          posted=linkedin_browser._posted(None, ext.get("posted_at") or ""),
                                          salary_text=ext.get("salary") or "", description=j.get("description")))
                token = (d.get("serpapi_pagination") or {}).get("next_page_token")
                if not token:
                    break
                params["next_page_token"] = token
    return out


EXA_FIELDS = {"type": "object", "required": ["one_open_job", "title", "company", "location", "pay", "experience"], "properties": {
    "one_open_job": {"type": "boolean", "description": "True only if the page is one specific job that still takes applications, not a list of jobs, an article or a closed job"},
    "title": {"type": "string", "description": "Job title only"},
    "company": {"type": "string", "description": "The employer, not the job site"},
    "location": {"type": "string", "description": "City and country; start with Remote if remote. Empty if not stated"},
    "pay": {"type": "string", "description": "Pay exactly as written, with currency and period. Empty if not stated"},
    "experience": {"type": "string", "description": "Years of experience asked for, as written. Empty if not stated"}}}


def exa(q, ctx, log):
    out, since = [], (date.today() - timedelta(days=q["days"])).isoformat()
    for role in q["roles"]:
        for c in q["countries"] or [None]:
            r = requests.post("https://api.exa.ai/search", headers={"x-api-key": ctx["keys"]["exa_key"]}, timeout=90, json={
                "query": f"{role} job opening, " + (f"in {COUNTRIES[c]['name']}" if c else "fully remote") + ", one job posting on the employer's careers page",
                "type": "auto", "numResults": 25, "startPublishedDate": f"{since}T00:00:00.000Z", **({"userLocation": c} if c else {}),
                "excludeDomains": [d for s in ("linkedin.com", "indeed.com", "naukri.com") for d in (s, f"*.{s}")],  # searched directly
                "contents": {"text": {"maxCharacters": 8000}, "summary": {"query": "Facts of this job posting", "schema": EXA_FIELDS}}})
            d = r.json()
            if r.status_code != 200:
                raise RuntimeError("the Exa credit is used up" if r.status_code == 402 else d.get("error", f"HTTP {r.status_code}"))
            for p in d["results"]:
                j = json.loads(p.get("summary") or "{}")
                if j.get("one_open_job"):
                    out.append(jobber.job(source=f"Exa: {urlsplit(p['url']).netloc.removeprefix('www.')}", title=j.get("title"), company=j.get("company"),
                                          location=j.get("location"), remote=(j.get("location") or "").lower().startswith("remote"), url=p["url"],
                                          posted=(p.get("publishedDate") or "")[:10] or None, salary_text=j.get("pay"),
                                          experience_text=j.get("experience"), description=p.get("text")))
    return out


ADZUNA = {"GB", "US", "AT", "AU", "BE", "BR", "CA", "CH", "DE", "ES", "FR", "IN", "IT", "MX", "NL", "NZ", "PL", "SG", "ZA"}


def adzuna(q, ctx, log):
    out = []
    for c in ADZUNA.intersection(q["countries"]):
        for role in q["roles"]:
            r = requests.get(f"https://api.adzuna.com/v1/api/jobs/{c.lower()}/search/1", timeout=40, params={
                "app_id": ctx["keys"]["adzuna_id"], "app_key": ctx["keys"]["adzuna_key"], "what": role,
                "results_per_page": 50, "max_days_old": q["days"]})
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}: check the Adzuna id and key")
            for j in r.json().get("results", []):
                real = str(j.get("salary_is_predicted")) != "1"  # Adzuna guesses pay when the ad has none
                area = (j.get("location") or {}).get("display_name") or ""
                out.append(jobber.job(source="Adzuna", title=re.sub(r"<[^>]+>", "", j.get("title") or ""),
                                      company=(j.get("company") or {}).get("display_name"), location=f"{area}, {COUNTRIES[c]['name']}",
                                      url=j.get("redirect_url"), posted=jobber._iso(j.get("created")),
                                      sal_min=j.get("salary_min") if real else None, sal_max=j.get("salary_max") if real else None,
                                      currency=COUNTRIES[c]["currencycode"], interval="yearly", description=j.get("description")))
            time.sleep(1)
    return out


def job_emails(q, ctx, log):
    """Jobs from the alerts that job sites sent to your Gmail. Some of these sites turn programs away, but what they sent you is yours to read."""
    out, counts = [], {}
    for site, day, jobs in mail.alerts(ctx["keys"]["gmail"], ctx["keys"]["gmail_password"], date.today() - timedelta(days=q["days"])):
        counts.setdefault(site, []).append(len(jobs))
        out += [jobber.job(source=f"{site} alert", title=j["title"], company=j["company"], location=re.sub(r"\s*\((remote|hybrid|on-?site)\)", "", j["place"], flags=re.I), url=j["url"],
                           remote="remote" in j["place"].lower(), posted=day.isoformat(), salary_text=j["pay"], experience_text=j["years"]) for j in jobs]
    for site, found in counts.items():
        if not any(found):
            log(f"error: no job could be read in {len(found)} emails from {site}")
    return out


def catalogue(q, ctx, log):
    """The public job catalogue of the career-ops project. It is asked with the job titles, the countries and a date, and nothing about you."""
    since, out = f"{date.today() - timedelta(days=q['days'])}T00:00:00Z", []
    asks = deque(({"query": role, "first_seen_since": since, "limit": 50} | ({"candidate_country": c} if c else {"workplace": "remote"}), 1)
                 for c in q["countries"] or [None] for role in q["roles"])
    for _ in range(24):  # career-ops itself asks at most 24 times in one search, with this pause, and reads at most 4 pages of one answer
        if not asks:
            break
        ask, page = asks.popleft()
        time.sleep(1.1)
        try:
            r = requests.post("https://mcp.career-ops.org/mcp", timeout=30, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search_postings", "arguments": ask}},
                              headers={"Accept": "application/json", "MCP-Protocol-Version": "2025-06-18", "User-Agent": "Mozilla/5.0 (compatible; JobFinder/1.0; personal job search)"})
            answer = (r.json().get("result") or {}).get("structuredContent") or {}
            if "results" not in answer:  # busy, or switched off for a while
                raise ValueError(answer.get("error") or f"HTTP {r.status_code}")
        except (requests.RequestException, ValueError) as e:  # what was read before still counts
            log(f"error: the catalogue gave no answer: {e}")
            break
        for x in answer["results"]:
            pay = x.get("salary") or {}
            out.append(jobber.job(source="catalogue", title=x["title"], company=(x.get("employer") or {}).get("name"), location="; ".join(x.get("locations") or []),
                                  remote=x.get("workplace") == "remote", url=x["url"], posted=x.get("posted_on"), sal_min=pay.get("min"), sal_max=pay.get("max"),
                                  currency=pay.get("currency"), interval={"day": "daily"}.get(pay.get("period"), f"{pay.get('period') or 'year'}ly")))
        if page < 4 and answer.get("next_cursor"):
            asks.append((ask | {"cursor": answer["next_cursor"]}, page + 1))
    return out


# The job boards that investors run for the companies they back, all made with Consider.
INVESTORS = {"Peak XV": "careers.peakxv.com", "Surge": "jobs.surgeahead.com", "Lightspeed": "jobs.lsvp.com", "Bessemer": "jobs.bvp.com", "a16z portfolio": "portfoliojobs.a16z.com",
             "Sequoia": "jobs.sequoiacap.com", "GV": "jobs.gv.com", "Felicis": "jobs.felicis.com", "Kleiner Perkins": "jobs.kleinerperkins.com",
             "Bain Capital Ventures": "jobs.baincapitalventures.com"}


def board_requests(q: dict, chosen: set[str]) -> list[dict]:
    """career-ops board entries for this search. `group` is the source they count under."""
    slug, roles = sites.slug, q["roles"]
    want, out = set(q["countries"]), []

    def add(group, name, provider, **kw):
        out.append({"group": group, "name": name, "provider": provider, **kw})
    if "startups" in chosen:
        for r in q["roles"]:
            if want:
                add("startups", "Wellfound", "wellfound", max_pages=5, wellfound={
                    "roles": [slug(r)], "locations": [slug(COUNTRIES[c]["name"]) for c in want], "max_companies": 0})
            if q["remote"]:
                add("startups", "Wellfound", "wellfound", max_pages=5, wellfound={"roles": [slug(r)], "remote": True, "max_companies": 0})
            add("startups", "a16z", "a16z-speedrun-talent", q=r)
        for name, host in INVESTORS.items():
            add("startups", name, "consider", careers_url=f"https://{host}/jobs", consider_posted_since=f"P{q['days']}D")
    if "remote" in chosen and q["remote"]:
        for r in q["roles"]:
            add("remote", "Himalayas", "himalayas", q=r, max_pages=5)
        for name, provider in (("Remotive", "remotive"), ("RemoteOK", "remoteok"), ("Jobicy", "jobicy"),
                               ("We Work Remotely", "weworkremotely"), ("Working Nomads", "workingnomads")):
            add("remote", name, provider)
    if "local" in chosen:
        if "IN" in want:
            add("local", "Internshala", "internshala", max_pages=80)  # it has no keyword search, so its list is read page by page
        if "US" in want:
            add("local", "Built In", "builtin", builtin={"queries": roles, "max_pages": 3})
        if "CA" in want:
            add("local", "Job Bank Canada", "jobbankca", jobbankca={"keywords": roles}, max_pages=2)
        if "SG" in want:
            add("local", "MyCareersFuture", "mycareersfuture", mycareersfuture={"keywords": roles}, max_pages=2)
        if want & {"SG", "MY", "ID", "PH", "VN"}:
            add("local", "Tech in Asia", "techinasia", max_pages=2)
        if "TW" in want:
            add("local", "Yourator", "yourator", max_pages=60)
        if "DE" in want:
            add("local", "Arbeitsagentur", "arbeitsagentur", arbeitsagentur={"keywords": roles, "days": q["days"]})
        if any(COUNTRIES[c]["continentcode"] == "EU" for c in want):
            add("local", "Arbeitnow", "arbeitnow", max_pages=5)
        if codes := sorted(want & _WTTJ):
            add("local", "Welcome to the Jungle", "wttj", wttj={
                "filters": " OR ".join(f"offices.country_code:{c}" for c in codes), "queries": roles, "max_hits": 500})
        for c in sorted(want & {"SE", "DK", "NO", "FI"}):
            add("local", "The Hub", "thehub", thehub={"countryCode": c}, max_pages=15)
        if "SE" in want:
            add("local", "Platsbanken", "platsbanken", platsbanken={"keywords": roles}, max_pages=2)
        if "DK" in want:
            for r in roles:
                add("local", "Jobindex", "jobindex", careers_url=f"https://www.jobindex.dk/jobsoegning?q={quote_plus(json.dumps(r))}")
                add("local", "it-jobbank", "itjobbank", careers_url=f"https://www.it-jobbank.dk/jobsoegning?q={quote_plus(json.dumps(r))}")
        if "PL" in want:
            for r in roles:
                add("local", "Just Join IT", "justjoin", api=f"https://justjoin.it/api/candidate-api/offers?keywords={quote_plus(r)}", max_pages=3)
                add("local", "No Fluff Jobs", "nofluffjobs", careers_url="https://nofluffjobs.com/pl", search=r, page_size=100, max_pages=2)
            add("local", "Bulldogjob", "bulldogjob", careers_url="https://bulldogjob.pl/companies/jobs", max_pages=20)
        if "PT" in want:
            add("local", "ITJobs", "itjobs")
        if want & {"PT", "ES"}:
            add("local", "Landing.jobs", "landingjobs")
        if "ES" in want:
            add("local", "Manfred", "manfred", lang="EN")
        if "BE" in want:
            add("local", "VDAB", "vdab", vdab={"keywords": roles, "days": q["days"]})
        if "CZ" in want:
            add("local", "Prace.cz", "pracecz", pracecz={"keywords": roles}, max_pages=3)
    return out


# Countries with a useful number of jobs on Welcome to the Jungle.
_WTTJ = {"FR", "US", "GB", "CA", "DE", "IE", "ES", "NL", "IN", "IT", "PL", "BE", "AU", "IL", "PT", "CZ", "EE", "CH", "LU", "SG", "JP", "NZ", "AE",
         "AT", "SE"}
# National boards name only a town, and "Halle" alone would be read as the German one.
_NATIONAL = {"Internshala": "India", "MyCareersFuture": "Singapore", "Arbeitsagentur": "Germany", "Platsbanken": "Sweden", "Jobindex": "Denmark",
             "it-jobbank": "Denmark", "VDAB": "Belgium", "ITJobs": "Portugal", "Prace.cz": "Czechia", "Yourator": "Taiwan", "Job Bank Canada": "Canada"}
_POLISH = {"Just Join IT", "No Fluff Jobs", "Bulldogjob"}  # these also list jobs in other countries


def country_sites() -> dict:
    """What picking a country searches, and which of its sites have to be opened by hand. For the page."""
    out = {}
    for c in COUNTRIES:
        names = {b["name"] for b in board_requests({"roles": ["x"], "countries": [c], "days": 14, "remote": False}, {"local"})}
        names |= {n for n, (where, _) in sites.READERS.items() if c in where}
        if names - {"Arbeitnow"} or c in sites.LINKS:
            out[c] = {"searched": sorted(names, key=str.lower), "links": sites.LINKS.get(c, {}), "guide": sites.GUIDES.get(c)}
    return out


def from_board(j: dict, name: str, group: str) -> dict:
    """career-ops job -> jobber job."""
    pay, loc = j.get("salary") or {}, j.get("location") or ""
    own = group in ("companies", "fair")
    remote = group == "remote" or j.get("workplaceType") == "remote"
    home = _NATIONAL.get(name) or ("Poland" if name in _POLISH and not locate(loc)[0] else "")
    if home and home not in loc:
        loc = f"{loc}, {home}".strip(", ")
    return jobber.job(source="Company page" if own else name, title=j.get("title"),
                      company=j.get("company") or (name if own else ""), location=loc, remote=remote, url=j.get("url"),
                      posted=jobber._iso(j.get("postedAt")), sal_min=pay.get("min"), sal_max=pay.get("max"), currency=pay.get("currency"),
                      interval="yearly", description=j.get("description"))


# ---------------- the search ----------------

def clean(form: dict) -> dict:
    """Checked search input. Raises ValueError with a message for the page."""
    listed = lambda k: [x.strip() for x in form.get(k) or [] if str(x).strip()]  # noqa: E731
    try:
        q = dict(roles=listed("roles"), countries=listed("countries"), cities=listed("cities"), exclude=listed("exclude"),
                 sources=[s for s in listed("sources") if s in SOURCES], remote=bool(form.get("remote")),
                 years=float(form["years"]) if form.get("years") not in (None, "") else None,
                 min_salary=float(form.get("min_salary") or 0), currency=str(form.get("currency") or "").strip().upper(),
                 days=int(form.get("days") or 14), save_max=int(form.get("save_max") or 0))
    except (TypeError, ValueError):
        raise ValueError("Years, salary and limits must be numbers.") from None
    if not q["roles"] or not all(words(r) for r in q["roles"]):
        raise ValueError("Enter at least one role.")
    if len(q["roles"]) > 10:
        raise ValueError("Use at most 10 roles: every role is one more request to every site.")
    if unknown := [c for c in q["countries"] if c not in COUNTRIES]:
        raise ValueError(f"Unknown country: {', '.join(unknown)}")
    q["currency"] = q["currency"] or (COUNTRIES[q["countries"][0]]["currencycode"] if q["countries"] else "") or "USD"
    if q["currency"] not in CURRENCIES:
        raise ValueError(f"Unknown currency: {q['currency']}. Use a code like INR or EUR.")
    q["exclude"] = [x for x in q["exclude"] if not any(filters._has(r, [x]) for r in q["roles"])]  # "manager" when searching for managers
    if not q["countries"] and not q["remote"]:
        raise ValueError("Add a country, or include remote jobs.")
    if not q["sources"]:
        raise ValueError("Choose at least one place to search.")
    if len(q["countries"]) > 10 and {"linkedin", "indeed", "google", "exa", "adzuna"} & set(q["sources"]):
        raise ValueError("Pick at most 10 countries, or untick LinkedIn, Indeed, Google Jobs, Exa and Adzuna: they are read once per country and block or charge for heavy use.")
    if not 1 <= q["days"] <= 90 or q["save_max"] < 0 or q["min_salary"] < 0 or (q["years"] or 0) < 0:
        raise ValueError("Posting age must be 1 to 90 days, and no number can be negative.")
    return q


def skip_reason(source: str, q: dict, secrets: dict) -> str | None:
    if source == "naukri" and "IN" not in q["countries"]:
        return "India only"
    if source == "indeed" and not q["countries"]:
        return "needs a country"
    if source == "remote" and not q["remote"]:
        return "remote jobs are off"
    if source == "local" and not board_requests(q, {"local"}) and not country_readers(q):
        return "no site for these countries"
    if source == "google" and not secrets.get("serpapi_key"):
        return "no SerpApi key"
    if source == "exa" and not secrets.get("exa_key"):
        return "no Exa key"
    if source == "mail" and not secrets.get("gmail"):
        return "Gmail is not connected"
    if source == "adzuna":
        if not (secrets.get("adzuna_id") and secrets.get("adzuna_key")):
            return "no Adzuna key"
        if not ADZUNA.intersection(q["countries"]):
            return "not available in these countries"
    return None


def country_readers(q: dict) -> dict:
    return {n: (read, sorted(where & set(q["countries"]))) for n, (where, read) in sites.READERS.items() if where & set(q["countries"])}


def search(q: dict, secrets: dict, status: dict, known: set[str], known_urls: set[str]) -> list[dict]:
    """Run every chosen source at the same time. `status` is filled in per source for the page to show.
    One source failing never stops the others."""
    rates = exchange_rates(q["currency"], print)
    fair = fair_companies(print)
    ctx = {"rates": rates, "keys": secrets, "known_urls": known_urls}
    cfg = jobber_cfg(q, rates)
    rows: dict[str, list[dict]] = {}
    for s in q["sources"]:
        why = skip_reason(s, q, secrets)
        status[s] = {"state": "skipped" if why else "running", "read": 0, "matched": 0, "problems": [why] if why else [], "sites": {}}
        rows[s] = []
    active = [s for s in q["sources"] if status[s]["state"] == "running"]

    counting = threading.Lock()

    def take(s, jobs, site=""):
        fits = [r for j in jobs if (r := judge(j, q, cfg))]
        with counting:
            rows[s] += fits
            status[s]["read"] += len(jobs)
            status[s]["matched"] += len(fits)
            if site and s not in ("companies", "fair"):
                read, matched = status[s]["sites"].get(site, (0, 0))
                status[s]["sites"] = status[s]["sites"] | {site: (read + len(jobs), matched + len(fits))}

    def problem(s, text):
        if text not in status[s]["problems"]:
            status[s]["problems"].append(text)

    def direct(s, fetch):
        def log(line):
            if re.search(r"error|block|limit|not installed|: .*(failed|exception)", line, re.I):
                problem(s, line.strip().removeprefix("error: ")[:200])
        try:
            take(s, fetch(q, ctx, log))
        except Exception as e:  # a site changing its page must not lose the other sites' results
            problem(s, (str(e) if type(e) is RuntimeError else f"{type(e).__name__}: {e}")[:200])
        finish(s)

    def finish(s):
        status[s]["state"] = "failed" if status[s]["problems"] and not status[s]["read"] else "done"

    def own_reader(group, name, read, codes):
        try:
            take(group, [j | {"source": name} for j in read(q, codes)], name)
        except Exception as e:  # one site changing its page must not lose the others
            problem(group, f"{name}: {type(e).__name__}: {e}"[:200])

    def boards(groups):
        with ThreadPoolExecutor(max_workers=8) as pool:
            if "startups" in groups:
                pool.submit(own_reader, "startups", "Hacker News", sites.hacker_news, [])
            if "local" in groups:
                for name, (read, codes) in country_readers(q).items():
                    pool.submit(own_reader, "local", name, read, codes)
            career_ops(groups)
        for s in groups:
            finish(s)

    def career_ops(groups):
        if "fair" in groups and not fair:
            problem("fair", "the company list on GitHub did not load")
        try:
            DATA.mkdir(mode=0o700, exist_ok=True)  # boards.mjs keeps its list of company boards here
            # The two settings matter only where the web is reached through a proxy, as on the cloud computers of AI apps.
            p = subprocess.Popen([NODE, HERE / "boards.mjs", CAREER_OPS], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                 env=os.environ | {"NODE_USE_ENV_PROXY": "1", "CAREER_OPS_TRUST_PROXY_EGRESS": "1"})
            with p:
                p.stdin.write(json.dumps({"boards": board_requests(q, groups), "companies": "companies" in groups,
                                         "fair": list(fair.values()) if "fair" in groups else [], "cache": str(DATA / "fair_boards.json")}))
                p.stdin.close()
                for line in p.stdout:
                    if not line.startswith('{"name"'):
                        continue
                    d = json.loads(line)
                    if "error" in d:
                        problem(d["group"], f"{d['name']}: {d['error'].split(' — ', 1)[-1]}")
                    else:
                        take(d["group"], [from_board(j, d["name"], d["group"]) for j in d["jobs"]], d["name"])
            if p.returncode:
                raise RuntimeError("the career-ops readers stopped early")
        except (OSError, RuntimeError, ValueError) as e:
            for s in groups:
                problem(s, str(e)[:200])

    fetchers = {"linkedin": linkedin, "indeed": jobspy("indeed"), "naukri": jobspy("naukri"), "google": google, "exa": exa, "adzuna": adzuna, "mail": job_emails, "catalogue": catalogue}
    groups = {s for s in active if s not in fetchers}
    with ThreadPoolExecutor(max_workers=len(fetchers) + 1) as pool:
        for s in active:
            if s in fetchers:
                pool.submit(direct, s, fetchers[s])
        if groups:
            pool.submit(boards, groups)

    out = merge([r for s in q["sources"] for r in rows[s]], known)
    add_process(out, fair)
    return out


def merge(rows: list[dict], known: set[str]) -> list[dict]:
    """Best-documented first, then newest; one row per job; jobs already in the tracker left out.
    A repeat passes on what only its site knows, such as "no Swedish needed"."""
    rows = sorted(rows, key=lambda r: (r["confirmed"], r["posted"] or ""), reverse=True)
    seen, out = dict.fromkeys(known), []
    for r in rows:
        k = keys(r["company"], r["title"], r["url"])
        if hit := k & seen.keys():
            first = next((seen[x] for x in hit if seen[x]), None)
            if first and r["tip"] and r["tip"] not in first["notes"]:
                first["notes"] = "; ".join(filter(None, (first["notes"], r["tip"])))
        else:
            first = r
            out.append(r)
        for x in k:
            seen.setdefault(x, first)
    return out
