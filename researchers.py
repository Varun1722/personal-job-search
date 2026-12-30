"""Finds the people who publish on a topic: what kind of researcher they are, their papers, and the email addresses they print on them.

OpenAlex lists the papers, their authors and where they work. An address comes only from a paper: its
affiliation lines, its arXiv page, or its open copy in Europe PMC. It is used only when it clearly
belongs to one author. GitHub is left out on purpose: it forbids using profiles for unsolicited email.
"""
from __future__ import annotations

import re
import textwrap
import time
import unicodedata
from datetime import date, timedelta

import requests
from bs4 import BeautifulSoup

AGENT = {"User-Agent": "Mozilla/5.0 (compatible; JobFinder/1.0; personal research search)"}
_GROUP = re.compile(r"\bAI\b|(?i:\b(labs?|team|group|institute|university|consortium|collaboration|inc|research|foundation|project|network|society|cent(er|re))\b)")
_EMAIL = re.compile(r"[{\[(<]([^{}\[\]()<>@]{2,300})[}\])>]\s*@\s*([\w-]+(?:\.[a-z\d-]+)+)|([\w.+-]+)@([\w-]+(?:\.[a-z\d-]+)+)")
_NAME = r"(?:(?:first|last|given|family|fore|sur|full|user|your)?[-_]?name|first|last|initials?|vorname|nachname|prenom|nom|nome|cognome)"
_FORM = re.compile(rf"(?:[a-z][._-])?{_NAME}(?:[._-]?{_NAME})*", re.I)  # "firstname.lastname@x.edu" tells how addresses are built there, it is nobody's
# "We propose X" says more about a paper than "We find that Y is slow", so the first kind of sentence is looked for first.
_DID = [re.compile(r"\b(we|(this|our) (paper|work|study|article|survey|thesis|tutorial|report|system|approach|method))\b.*?\b(" + verbs + ")", re.I) for verbs in (
    "propos|present|introduc|develop|design|buil[dt]|creat|releas|describ|survey|review|provid|offer",
    "show|demonstrat|find|found|stud|investigat|analy|explor|evaluat|benchmark|characteri|argue|identif|examin|address|compar|discuss|cover")]
KINDS = {"student": "Probably a PhD student or postdoc", "professor": "Probably a professor or group lead", "company": "Works at a company", "": "Co-author"}


def papers(topic: str, years: int, key: str = "") -> list[dict]:
    """The 200 papers that fit the topic best."""
    since = date.today() - timedelta(days=365 * years)
    r = requests.get("https://api.openalex.org/works", headers=AGENT, timeout=60, params={
        "search": topic, "filter": f"from_publication_date:{since},is_retracted:false", "per_page": 200,
        "select": "id,title,publication_date,authorships,locations,ids,abstract_inverted_index", **({"api_key": key} if key else {})})
    if r.status_code == 429:
        raise RuntimeError("OpenAlex's free searches for this network are used up for today. A free key from openalex.org gives you your own: "
                           "add it in Settings, or set OPENALEX_KEY.")
    r.raise_for_status()
    out: dict[str, dict] = {}
    for w in r.json()["results"]:
        links = [x.get("landing_page_url") or "" for x in w["locations"]]
        arxiv = next((m[1] for x in links if (m := re.search(r"arxiv\.org/abs/(\d{4}\.\d{4,5})", x))), None)
        pmc = re.search(r"\d+", (w["ids"].get("pmcid") or "").rsplit("/", 1)[-1])
        title = re.sub(r"\s+([:,;])", r"\1", " ".join(re.sub(r"<[^>]+>", "", w["title"] or "Untitled").split()))
        this = {"id": w["id"], "title": title, "date": w["publication_date"], "arxiv": arxiv, "pmc": pmc and pmc[0], "url": next(filter(None, links), w["id"]),
                "pdf": next((x["pdf_url"] for x in w["locations"] if x.get("is_oa") and x.get("pdf_url")), ""), "about": _abstract(w.get("abstract_inverted_index")),
                "authors": [_author(a, w["id"]) for a in w["authorships"]]}
        paper = out.setdefault(title.lower(), this)
        for k in ("arxiv", "pmc", "pdf", "about"):  # the same paper listed twice, often once per place it can be read
            paper[k] = paper[k] or this[k]
    for paper in out.values():
        if paper["arxiv"]:  # free to read, other than many journals
            paper |= {"url": f"https://arxiv.org/abs/{paper['arxiv']}", "pdf": f"https://arxiv.org/pdf/{paper['arxiv']}"}
    return list(out.values())


def _abstract(places: dict | None) -> str:
    """The summary of a paper. OpenAlex gives it as {word: [places]}."""
    words = {at: word for word, several in (places or {}).items() for at in several}
    text = re.sub(r"\\[a-z]+\{([^{}]*)\}", r"\1", re.sub(r"<[^>]+>", " ", " ".join(words[at] for at in sorted(words))))
    return re.sub(r"^(Abstract|ABSTRACT)(\s*[:.—–-]+\s*|\s+(?=[A-Z]))", "", " ".join(text.split()))


def did(about: str) -> str:
    """The sentence of a summary that says what the authors did."""
    sentences = re.split(r"(?<=[.?!])(?<!e\.g\.)(?<!i\.e\.)(?<! al\.)(?<!vs\.)\s+(?=[A-Z\"“(])", about)
    return textwrap.shorten(next((s for kind in _DID for s in sentences if kind.search(s)), ""), 300, placeholder=" …")


def _author(a: dict, paper: str) -> dict:
    printed, listed = a.get("raw_author_name") or "", a["author"].get("display_name") or ""
    if printed.count(",") == 1 and not re.search(r",\s*(jr|sr|i{2,3}|iv|m\.?d|ph\.?d|[bm]\.?sc)\b", printed, re.I):  # "Doe, Jane"
        printed = " ".join(reversed([p.strip() for p in printed.split(",")]))
    name = printed if re.fullmatch(r"[^\d*†‡§,;:()@]{4,60}", printed) else listed
    places = a.get("institutions") or []
    at = next((i for i in places if i.get("type") == "education"), places[0] if places else {})  # a student who was an intern lists the company too
    where = re.sub(r"\s*\([^()]*\)$", "", at.get("display_name") or "")  # "Acme (India)": the country is known anyway
    return {"id": a["author"].get("id") or f"{name}|{where or paper}".lower(),  # OpenAlex could not tell who this is: a name alone can be two people
            "name": name, "where": where, "country": at.get("country_code") or "", "type": at.get("type") or "", "places": {i["display_name"] for i in places if i.get("display_name")},
            "lines": a.get("raw_affiliation_strings") or []}


def rank(works: list[dict]) -> list[dict]:
    """Authors, best match first. First authors count most, then last authors, who usually lead the group. Their own papers come before those they helped on."""
    listed: dict[str, list[dict]] = {}
    for n, w in enumerate(works):
        last, team = len(w["authors"]) - 1, {a["id"] for a in w["authors"]}
        for i, a in enumerate(w["authors"]):
            if not _GROUP.search(a["name"]):  # "Some Lab" signed the paper
                listed.setdefault(a["id"], []).append({
                    "paper": w, "author": a, "team": team, "points": (1 if i == 0 else 0.7 if i == last else 0.25) / (1 + n / 50),
                    "role": "only author" if not last else "first author" if i == 0 else "last author" if i == last else "co-author"})
    people = []
    for found in listed.values():
        mine = sorted(_one_person(found), key=lambda x: (x["role"] == "co-author", -x["points"]))
        at = next((x["author"] for x in mine if x["author"]["where"]), mine[0]["author"])
        people.append(at | {"name": mine[0]["author"]["name"], "email": "", "email_from": None, "score": sum(x["points"] for x in mine), "papers": mine})
    return sorted(people, key=lambda p: -p["score"])


def _one_person(found: list[dict]) -> list[dict]:
    """The papers that are surely by one person, because they share another author or a workplace. OpenAlex sometimes takes two people with one name for one."""
    groups: list[list[dict]] = []
    for x in found:
        near, far = [x], []
        for g in groups:
            if any(len(x["team"] & y["team"]) > 1 or x["author"]["places"] & y["author"]["places"] for y in g):  # more than one: they are in both themselves
                near = g + near
            else:
                far.append(g)
        groups = [near, *far]
    return max(groups, key=lambda g: sum(x["points"] for x in g))


def kind(p: dict) -> str:
    """What someone's papers say about them, a key of KINDS. The first author did the work, the last one usually leads the group."""
    roles = [x["role"] for x in p["papers"]]
    last = roles.count("last author")
    first = len(roles) - last - roles.count("co-author")
    return "company" if p["type"] == "company" else "professor" if last > first else "student" if first else ""


# ---------------- whose address is it ----------------

def emails(text: str) -> list[str]:
    """Every address of a person in a text. "{ann, bo.li}@x.edu" is two."""
    out = []
    for m in _EMAIL.finditer(text):
        names = [n.strip(".") for n in (re.split(r"[,;|/\s]+", m[1].strip()) if m[1] else [m[3]])]
        out += [f"{n}@{(m[2] or m[4]).lower()}" for n in names if n and not _FORM.fullmatch(n)]
    return out


def _letters(s: str) -> str:
    s = s.replace("ı", "i").replace("ł", "l").replace("Ł", "L").replace("ø", "o").replace("Ø", "O").replace("ß", "ss")
    return re.sub(r"[^a-z]", "", unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower())


def fits(email: str, name: str) -> int:
    """How well the part before the @ spells this name. 3: jane.doe, jdoe, janed. 2: mhchen for Minho Chen. 1: only one name, doe. 0: not at all."""
    names = [t for t in map(_letters, re.split(r"[\s\-]+", name)) if t]
    if len(names) < 2:
        return 0
    first, last, given = names[0], names[-1], "".join(names[:-1])
    parts = [p for p in map(_letters, re.split(r"[._+-]", email.split("@")[0])) if p]
    whole = "".join(parts)
    if last in parts and any(t in parts for t in names[:-1]):
        return 3
    initials, others = "".join(t[0] for t in names[:-1]), "".join(t[0] for t in names[1:])
    if len(whole) >= 4 and whole in {first + last, last + first, given + last, last + given, first[0] + last, last + first[0], first + others,
                                     last[0] + first, initials + last, last + initials}:
        return 3
    rest = whole.removesuffix(last) if whole.endswith(last) else whole.removeprefix(last) if whole.startswith(last) else None
    if rest and len(whole) >= 4 and rest[0] == given[0] and (left := iter(given)) and all(c in left for c in rest):  # letters of the first name, in order
        return 2
    return int(len(last) >= 4 and (last in parts or rest is not None and len(rest) <= 3) or len(first) >= 4 and first == whole)


def assign(names: list[str], text: str, blocks: list[tuple[str, str]] = (), sure: bool = False) -> dict[int, str]:
    """{author position: address}. An address that could be two people's, or nobody's, is dropped: writing to the wrong person is worse.
    `blocks` are parts of a page that describe one author each: (name shown, all text). Some pages print them one place off, so
    unless the source is `sure`, blocks count only when they agree with the addresses that spell a name."""
    plain, spelled = [_letters(n) for n in names], {}
    for m in _EMAIL.finditer(text):
        for email in emails(m[0]):
            score = [fits(email, n) for n in names]
            who = [i for i, s in enumerate(score) if s and s == max(score)]
            if not who and (near := re.search(r"([^()<>@{}]{4,60}?)\s*[(<:]\s*(?:e-?mail:?\s*)?$", text[:m.start()], re.I)):  # "Jane Doe <q17@..."
                who = [i for i, n in enumerate(plain) if n and _letters(near[1]).endswith(n)]
            if len(who) == 1:
                spelled.setdefault(email, who[0])
    placed = {}
    for shown, about in blocks:
        found, who = set(emails(about)), [i for i, n in enumerate(plain) if n and n in _letters(shown)]
        if len(found) == 1 and len(who) == 1:
            placed.setdefault(found.pop(), who[0])
    agree = [spelled[e] == i for e, i in placed.items() if e in spelled]
    out: dict[int, str] = {}
    for source in ([placed, spelled] if sure else [spelled, placed] if agree and all(agree) else [spelled]):
        for email, i in source.items():
            if email not in out.values():
                out.setdefault(i, email)
    return out


# ---------------- reading a paper ----------------

def read_arxiv(paper: str, names: list[str]) -> dict[int, str]:
    r = requests.get(f"https://arxiv.org/html/{paper}", headers=AGENT, timeout=60)
    if r.status_code == 404:  # no web version of this paper
        return {}
    r.raise_for_status()
    return from_arxiv(r.text, names)


def from_arxiv(page: str, names: list[str]) -> dict[int, str]:
    top = BeautifulSoup(page.partition("<section")[0], "html.parser")  # authors print their addresses before the first section
    for tag in top.select("script, style, math"):
        tag.decompose()
    blocks = [(a.select_one(".ltx_personname").get_text(" "), a.get_text(" ")) for a in top.select(".ltx_role_author") if a.select_one(".ltx_personname")]
    return assign(names, top.get_text(" "), blocks)


def read_pmc(paper: str, names: list[str]) -> dict[int, str]:
    r = requests.get(f"https://www.ebi.ac.uk/europepmc/webservices/rest/PMC{paper}/fullTextXML", headers=AGENT, timeout=20)
    if r.status_code == 404:
        return {}
    r.raise_for_status()
    return from_pmc(r.text, names)


def from_pmc(xml: str, names: list[str]) -> dict[int, str]:
    top = BeautifulSoup(xml.partition("</article-meta>")[0], "html.parser")
    people = top.select("contrib[contrib-type=author]")
    shown = [" ".join(t.get_text(" ") for t in (p.select_one("given-names"), p.select_one("surname")) if t) for p in people]
    blocks = [(n, p.get_text(" ")) for n, p in zip(shown, people)]
    contact = [n for n, p in zip(shown, people) if p.get("corresp") == "yes" or p.select_one("xref[ref-type=corresp]")]
    if len(contact) == 1:  # the one corresponding author owns the one address
        blocks.append((contact[0], " ".join(e.get_text() for e in top.select("author-notes email, corresp email"))))
    return assign(names, " ".join(e.get_text() for e in top.select("email")), blocks, sure=True)


# ---------------- the search ----------------

def find(topic: str, years: int = 2, people: int = 20, key: str = "", cache: dict | None = None, log=lambda line: None, most: int = 20, who: str = "") -> list[dict]:
    """Who publishes on this topic: people with an address first, then best match first. Reads up to `most` papers for addresses.
    `cache` keeps {paper: {name as printed there: address}} between searches. `who` keeps only one of the KINDS."""
    cache = {} if cache is None else cache
    log("Looking up papers")
    works = papers(topic, years, key)
    top = [p for p in rank(works) if who in ("", kind(p))][:people]
    person = {p["id"]: p for p in top}

    def use(w: dict, found: dict[str, str]):
        for a in w["authors"]:
            p = person.get(a["id"])
            if p and a["name"] in found and not p["email"] and any(x["paper"] is w for x in p["papers"]):
                p["email"], p["email_from"] = found[a["name"]], {"title": w["title"], "url": w["url"]}
                if a["where"]:  # the workplace that goes with this address
                    p |= {k: a[k] for k in ("where", "country", "type")}

    for w in works:
        names = [a["name"] for a in w["authors"]]
        lines = [(a["name"], " ".join(a["lines"])) for a in w["authors"]]
        shared = [x for _, x in lines if sum(x == y for _, y in lines) > 1]
        use(w, {names[i]: e for i, e in assign(names, " ".join(x for _, x in lines), [b for b in lines if b[1] not in shared]).items()})
        use(w, cache.get(w["id"], {}))

    tried, ready = set(), 0.0
    for p in top * 2:  # one paper for everyone, then a second one for those still without an address
        mine = [x["paper"] for x in p["papers"]]
        w = next((w for w in mine if (w["arxiv"] or w["pmc"]) and w["id"] not in cache and w["id"] not in tried), None)
        if p["email"] or not w or len(tried) == most:
            continue
        tried.add(w["id"])
        log(f"Reading papers for email addresses: {len(tried)} of up to {most}, about 15 seconds each")
        time.sleep(max(0, ready - time.monotonic()))
        names = [a["name"] for a in w["authors"]]
        try:
            found = read_arxiv(w["arxiv"], names) if w["arxiv"] else read_pmc(w["pmc"], names)
        except requests.RequestException:
            continue
        finally:
            ready = time.monotonic() + (15 if w["arxiv"] else 10)  # what the robots.txt of arXiv and of Europe PMC ask for
        cache[w["id"]] = {names[i]: e for i, e in found.items()}
        use(w, cache[w["id"]])
    return [{k: p[k] for k in ("name", "where", "country", "email", "email_from")} | {"kind": kind(p), "label": KINDS[kind(p)], "papers": [
        {k: x["paper"][k] for k in ("title", "url", "pdf", "date", "about")} | {"role": x["role"], "did": did(x["paper"]["about"])} for x in p["papers"][:3]]}
        for p in sorted(top, key=lambda p: not p["email"])]
