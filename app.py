"""Job Finder: a local page to search many job sites at once, save the matches to Notion, and find researchers to write to.

`daily` and `researchers` do the same from a terminal or an AI app, and print the result.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import threading
import webbrowser
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

import finder
import researchers
from finder import DATA
from notion import NotionError, Tracker

PORT = 8770
KEYS = ("notion_token", "notion_database", "serpapi_key", "exa_key", "adzuna_id", "adzuna_key", "openalex_key")
DEFAULT_FORM = {"roles": [], "countries": [], "cities": [], "remote": True, "years": None, "min_salary": 0, "currency": "",
                "days": 14, "exclude": ["intern", "internship", "trainee", "director", "head of", "vice president", "principal",
                                        "staff", "architect", "manager"],
                "sources": ["linkedin", "indeed", "naukri", "startups", "remote", "local", "companies", "fair"], "save_max": 100}

busy = threading.Lock()
run = {"active": False, "step": "", "error": "", "sources": {}}


def load(name: str, default):
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def store(name: str, value) -> None:
    DATA.mkdir(mode=0o700, exist_ok=True)
    tmp = DATA / f"{name}.tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
    tmp.replace(DATA / name)


def tracker() -> Tracker | None:
    k = load("keys.json", {})
    return Tracker(k["notion_token"], k.get("notion_database", "")) if k.get("notion_token") else None


def save_rows(t: Tracker, last: dict, limit: int) -> None:
    """Add up to `limit` unsaved results. Progress is stored per row, so a failure never causes duplicates."""
    todo = [r for r in last["results"] if not r.get("saved")][:limit]
    try:
        for i, r in enumerate(todo, 1):
            run["step"] = f"Saving to Notion: {i} of {len(todo)}"
            t.add(r)
            r["saved"] = True
    finally:
        store("last.json", last)


def do_search(q: dict, choose=lambda found: found) -> list[dict]:
    """Search, keep what `choose` picks, and save it."""
    run["sources"] = {}
    run["step"] = "Reading your Notion tracker"
    t = tracker()
    known, links = t.existing() if t else (set(), set())
    run["step"] = "Searching. This takes 4 to 8 minutes for one country, and about a minute more for each extra one."
    results = choose(finder.search(q, load("keys.json", {}), run["sources"], known, links))
    last = {"at": datetime.now().isoformat(timespec="minutes"), "sources": run["sources"], "results": results}
    store("last.json", last)
    if t and q["save_max"]:
        save_rows(t, last, q["save_max"])
    return results


def do_save(limit: int) -> None:
    t, last = tracker(), load("last.json", {"results": []})
    if not t:
        raise NotionError("Connect Notion first.")
    run["step"] = "Reading your Notion tracker"
    known, _ = t.existing()
    for r in last["results"]:
        if finder.keys(r["company"], r["title"], r["url"]) & known:
            r["saved"] = True
    save_rows(t, last, limit)


# ---------------- only what is new since the last run ----------------

def look_back() -> int:
    """Days to search: back to the last day with a run, plus one, because evening jobs in the Americas still carry the day before."""
    before = [d for d in load("seen.json", {}).get("runs", []) if d < date.today().isoformat()]
    return min(30, (date.today() - date.fromisoformat(before[-1])).days + 1) if before else 1


def only_new(found: list[dict]) -> list[dict]:
    """Jobs first seen today. A second run on the same day repeats the list, so a lost answer can be asked for again.
    On the very first day nothing tells an undated job from an old one, so those are only remembered."""
    if not any(s["read"] for s in run["sources"].values()):
        raise RuntimeError("No site could be read. Is this computer online?")
    memory, today = load("seen.json", {}), date.today().isoformat()
    jobs, before, new = memory.get("jobs", {}), [d for d in memory.get("runs", []) if d < today], []
    for r in found:
        same = finder.keys(r["company"], r["title"], r["url"])
        first = min((jobs[k][0] for k in same if k in jobs), default=today)
        jobs |= {k: [first, today] for k in same}
        if first == today and (r["posted"] or before):
            new.append(r)
    month_ago = (date.today() - timedelta(days=30)).isoformat()
    store("seen.json", {"runs": [*before[-1:], today], "jobs": {k: days for k, days in jobs.items() if days[1] >= month_ago}})
    return new


def report(results: list[dict], sources: dict) -> str:
    """The new jobs as Markdown, for a terminal, an email or an AI app."""
    day, tidy = date.today(), lambda s: s.replace("[", "(").replace("]", ")")
    label = lambda s: finder.SOURCES.get(s, s).split(":")[0].split(" (")[0]  # noqa: E731
    out = [f"# {len(results) or 'No'} new job{'' if len(results) == 1 else 's'}, {day.day} {day:%B %Y}", ""]
    for i, r in enumerate(results, 1):
        facts = [r["company"] or "company not stated", r["location"], *(x for x in (r["pay"], r["experience"] + " years") if not x.startswith("Not "))]
        found = f"posted {r['posted']}" if r["posted"] else "no date given, first seen today"
        out.append(f"{i}. [{tidy(r['title'])}]({r['url']}): {tidy(', '.join(facts))}. {label(r['source'])}, {found}."
                   + (f" Note: {tidy(r['notes'])}." if r["notes"] else "") + (f" Contact: {r['email']}." if r["email"] else ""))
    trouble = [f"- {label(s)}: " + (v["problems"][0] if v["state"] == "failed" or len(v["problems"]) == 1 else f"{len(v['problems'])} pages")
               for s, v in sources.items() if v["problems"] and v["state"] != "skipped"]
    return "\n".join(out + (["", "Not everything could be read:", *trouble] if trouble else [])) + "\n"


# ---------------- researchers ----------------

def do_people(topic: str, years: int, people: int = 20) -> list[dict]:
    cache, key = load("papers.json", {}), load("keys.json", {}).get("openalex_key") or os.environ.get("OPENALEX_KEY", "")
    try:
        found = researchers.find(topic, years, people, key, cache, lambda line: run.update(step=line))
    finally:
        store("papers.json", cache)
    store("people.json", {"topic": topic, "at": datetime.now().isoformat(timespec="minutes"), "people": found})
    return found


def people_report(topic: str, people: list[dict]) -> str:
    out = [f"# {len(people)} people who publish on {topic}", ""]
    for i, p in enumerate(people, 1):
        where = ", ".join(filter(None, (p["where"], p["country"])))
        mail = f"{p['email']} (printed on {p['email_from']['url']})" if p["email"] else "no address on the papers read"
        out += [f"{i}. {p['name']}" + (f", {where}" if where else ""), f"   Email: {mail}",
                *(f"   - {x['role']}, {x['date'][:7]}: [{x['title']}]({x['url']})" for x in p["papers"])]
    return "\n".join(out) + "\n"


def start(work, *args) -> bool:
    if not busy.acquire(blocking=False):
        return False
    run.update(active=True, step="Starting", error="")

    def go():
        try:
            work(*args)
        except (NotionError, RuntimeError) as e:
            run["error"] = str(e)
        except Exception as e:
            run["error"] = f"{type(e).__name__}: {e}"
            raise
        finally:
            run.update(active=False, step="")
            busy.release()
    threading.Thread(target=go, daemon=True).start()
    return True


class Page(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, code=200, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def local(self) -> bool:
        """Only this page may call the app: other websites open in the browser are refused."""
        hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in hosts and (origin is None or origin.removeprefix("http://") in hosts):
            return True
        self.send({"error": "Forbidden"}, 403)
        return False

    def do_GET(self):
        if not self.local():
            return
        if self.path == "/":
            self.send((Path(__file__).parent / "index.html").read_bytes(), kind="text/html")
        elif self.path == "/api/setup":
            k = load("keys.json", {})
            self.send({"form": DEFAULT_FORM | load("form.json", {}), "sources": finder.SOURCES, "connected": {n: bool(k.get(n)) for n in KEYS},
                       "country_sites": finder.country_sites(),
                       "countries": sorted(([c["name"], iso] for iso, c in finder.COUNTRIES.items())),
                       "currencies": finder.CURRENCIES})
        elif self.path == "/api/run":
            self.send(run)
        elif self.path == "/api/results":
            self.send(load("last.json", {"at": "", "sources": {}, "results": []}))
        elif self.path == "/api/people":
            self.send(load("people.json", {"topic": "", "at": "", "people": []}))
        else:
            self.send({"error": "Not found"}, 404)

    def do_POST(self):
        if not self.local():
            return
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self.send({"error": "JSON only"}, 415)
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 100_000)))
            if self.path == "/api/search":
                q = finder.clean(body)
                if ok := start(do_search, q):
                    store("form.json", q)
            elif self.path == "/api/people":
                topic, years = str(body.get("topic") or "").strip()[:500], int(body.get("years") or 2)
                if not topic or not 1 <= years <= 20:
                    raise ValueError("Say what you are researching.")
                ok = start(do_people, topic, years)
            elif self.path == "/api/save":
                ok = start(do_save, int(body.get("limit") or 100))
            elif self.path == "/api/connect":
                k = load("keys.json", {}) | {n: str(body[n]).strip() for n in KEYS if body.get(n)}
                name = Tracker(k["notion_token"], k.get("notion_database", "")).name if k.get("notion_token") else ""
                store("keys.json", k)
                return self.send({"ok": True, "tracker": name})
            else:
                return self.send({"error": "Not found"}, 404)
            self.send({"ok": True} if ok else {"error": "A search is already running."}, 200 if ok else 409)
        except (ValueError, TypeError, AttributeError, NotionError) as e:
            self.send({"error": str(e)}, 400)


def command_line() -> argparse.Namespace:
    names = lambda text: [x.strip() for x in text.split(",") if x.strip()]  # noqa: E731

    def sites(text):
        chosen = names(text.lower())
        if wrong := [x for x in chosen if x not in finder.SOURCES]:
            raise argparse.ArgumentTypeError(f"unknown: {', '.join(wrong)}. Choose from {', '.join(finder.SOURCES)}")
        return chosen
    p = argparse.ArgumentParser(description="Job Finder. Without a command it opens the page.")
    commands = p.add_subparsers(dest="command")
    d = commands.add_parser("daily", help="print only the jobs that are new since the last run", argument_default=argparse.SUPPRESS,
                            description="Searches every chosen site and prints only the jobs that are new since the last run, or from the last day on the "
                                        "first run. Takes 3 to 8 minutes. What you leave out comes from the page's last search.")
    d.add_argument("--roles", type=names, help='job titles, like "AI engineer, data scientist"')
    d.add_argument("--countries", type=lambda s: [finder.country_code(x) for x in names(s)], help='like "India, Germany". Empty for remote jobs only')
    d.add_argument("--cities", type=names, help="only these cities")
    d.add_argument("--no-remote", dest="remote", action="store_false", help="leave out remote jobs")
    d.add_argument("--years", type=float, help="your years of experience")
    d.add_argument("--min-pay", dest="min_salary", type=float, help="lowest pay for a year, as a plain number. Jobs that state no pay are kept")
    d.add_argument("--currency", help="currency to show pay in, like INR. Left out: the currency of the first country")
    d.add_argument("--skip", dest="exclude", type=names, help='leave out titles with these words, like "intern, manager"')
    d.add_argument("--sources", type=sites, help=f"only these: {', '.join(finder.SOURCES)}")
    r = commands.add_parser("researchers", help="print who publishes on a topic, with the email addresses on their papers",
                            description="Prints who publishes on a topic, with the email addresses they print on their papers. People with an address come "
                                        "first, best match first. Takes about 5 minutes, because the paper sites ask programs to wait between papers.")
    r.add_argument("topic", help='a few words or a sentence, like "LLM inference"')
    r.add_argument("--years", type=int, default=2, help="papers from the last so many years (2)")
    r.add_argument("--people", type=int, default=20, help="how many people (20)")
    return p.parse_args()


def run_command(a: argparse.Namespace) -> str:
    if a.command == "researchers":
        if not a.topic.strip():
            raise ValueError("Say what you are researching.")
        return people_report(a.topic, do_people(a.topic, a.years, a.people))
    given = {k: v for k, v in vars(a).items() if k != "command"}
    q = finder.clean(DEFAULT_FORM | load("form.json", {}) | given | {"days": look_back()})
    new, note = [], ""

    def choose(found):
        new.extend(only_new(found))
        return new
    try:
        do_search(q, choose)
    except NotionError as e:
        if not new:
            raise
        note = f"\nNot saved to Notion: {e}\n"  # the list itself must still reach the person
    text = report(new, run["sources"]) + note
    (DATA / "new-jobs.md").write_text(text, encoding="utf-8")
    return text


if __name__ == "__main__":
    args = command_line()
    if args.command:
        print("Working. This can take several minutes.", file=sys.stderr, flush=True)
        try:
            with contextlib.redirect_stdout(sys.stderr):  # the readers' own messages are not part of the answer
                answer = run_command(args)
        except (ValueError, RuntimeError, NotionError, requests.RequestException) as e:
            sys.exit(f"Stopped: {e}")
        sys.stdout.reconfigure(encoding="utf-8")
        print(answer)
        sys.exit()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Page)
    print(f"Job Finder is running at http://127.0.0.1:{PORT}  (Ctrl+C to stop)", flush=True)
    if not os.environ.get("NO_BROWSER"):
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
