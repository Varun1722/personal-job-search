"""Job Finder: a local page that finds jobs and people to write to, and keeps track of every application.

The commands do the same from a terminal or an AI app, and print the result: `daily`, `researchers`, `pipeline`, `add` and `update`.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import json
import os
import sys
import threading
import time
import traceback
import webbrowser
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import requests

import finder
import mail
import outreach
import pipeline
import researchers
import store
import sync
from notion import NotionError, Tracker
from store import load, save

PORT = 8770
KEYS = ("notion_token", "notion_database", "emailfinder_key", "serpapi_key", "exa_key", "adzuna_id", "adzuna_key", "openalex_key",
        *(f"{ai}_{x}" for ai in outreach.APIS for x in ("key", "model")))
DEFAULT_FORM = {"roles": [], "countries": [], "cities": [], "remote": True, "years": None, "min_salary": 0, "currency": "",
                "days": 14, "exclude": ["intern", "internship", "trainee", "director", "head of", "vice president", "principal",
                                        "staff", "architect", "manager"],
                "sources": ["linkedin", "indeed", "naukri", "startups", "remote", "local", "companies", "fair", "mail"], "save_max": 100}
WEB = Path(__file__).parent / "web"
KINDS = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".woff2": "font/woff2"}
FILES = {f"/{f.relative_to(WEB).as_posix()}": f for f in WEB.rglob("*") if f.suffix in KINDS}

LATE_HOURS = 4  # how late a scheduled email may still go out. Then it waits for you: an email for 8 in the morning is not meant for 8 in the evening

busy, sending = threading.Lock(), threading.RLock()
run = {"active": False, "what": "", "step": "", "error": "", "sources": {}, "stop": False}
inbox = {"at": "", "error": ""}


def now() -> str:
    return datetime.now().isoformat(timespec="minutes")


def form() -> dict:
    q = DEFAULT_FORM | load("form.json", {})
    return q | {"currency": q["currency"] or "USD"}


def you() -> dict:
    return outreach.YOU | load("profile.json", {})


def tracker() -> Tracker | None:
    k = load("keys.json", {})
    return Tracker(k["notion_token"], k["notion_database"]) if k.get("notion_token") and k.get("notion_database") else None


def to_notion(t: Tracker, rows: list[dict]) -> None:
    for i, r in enumerate(rows, 1):
        run["step"] = f"Saving to Notion: {i} of {len(rows)}"
        t.add(r | {"title": r["role"], "notes": "\n".join(filter(None, (r["hints"], r["notes"]))), "email": r["contact"].get("email")})


# ---------------- work that takes a while, one at a time ----------------

def do_search(q: dict, choose=lambda found: found) -> list[dict]:
    """Search, keep what `choose` picks, and put it into the pipeline."""
    run["sources"] = {}
    run["step"] = "Reading your Notion tracker"
    t = tracker()
    known, links = t.existing() if t else (set(), set())
    run["step"] = "Searching. This takes 4 to 8 minutes for one country, and about a minute more for each extra one."
    results = choose(finder.search(q, load("keys.json", {}), run["sources"], known, links))
    fresh = pipeline.add_found(results)
    save("last.json", {"at": now(), "sources": run["sources"], "found": len(results), "new": len(fresh)})
    if t and q["save_max"]:
        to_notion(t, fresh[:q["save_max"]])
    return results


def do_save(ids: list[str]) -> None:
    """Copy pipeline entries to Notion, leaving out what is there already."""
    t = tracker()
    if not t:
        raise NotionError("Connect Notion first.")
    run["step"] = "Reading your Notion tracker"
    known, _ = t.existing()
    to_notion(t, [r for r in pipeline.rows() if r["id"] in ids and not finder.keys(r["company"], r["role"], r["url"]) & known])


def do_bring_in() -> None:
    t = tracker()
    if not t:
        raise NotionError("Connect Notion first.")
    run["step"] = "Reading your Notion tracker"
    pipeline.bring_in(list(t.rows()))


def find_contact(r: dict, me: dict) -> dict:
    return outreach.find_contact(r, me, load("keys.json", {}).get("emailfinder_key", ""))


def do_prepare() -> None:
    """Get as many emails ready as are left for today: the best fits first, who to write to, then the email."""
    me, q = you(), form()
    if not (me["one_line"] or me["proudest"]):
        raise RuntimeError("First fill in “You in one line” on the You page. Every email is built on it.")
    writer, searcher, seen = outreach.chosen_ai(me), outreach.chosen_ai(me, web=True), pipeline.view(q, me)
    want, ready, looked, trouble = seen["today"]["left"], 0, 0, 0
    if want < 1:
        raise RuntimeError("You already reached today's number. You can raise it in Settings.")
    wrote_to = {finder.plain(r["company"]) for r in seen["rows"] if r["sent"] or r.get("later")}
    picked = [r for r in seen["rows"] if r["next"]["text"] == "Ready to send"]  # some of them only have a shared inbox so far
    others = [r for r in seen["rows"] if r["next"]["kind"] in ("apply", "contact") and not (r["contact"].get("email") or r.get("skip") or r.get("searched"))
              and (r["site"] or searcher) and finder.client(r["company"]) and finder.plain(r["company"]) not in wrote_to]
    for r in sorted(picked, key=pipeline.best_first) + sorted(others, key=pipeline.best_first):
        if run["stop"] or ready >= want or looked >= 2 * want:  # a search for a contact takes a minute of your AI plan: do not go on for ever
            break
        run["step"] = f"{ready} of {want} emails ready. Now: {r['company']}"
        try:
            if not r["contact"].get("email") or r["shared"] and searcher and not r.get("searched"):
                looked += 1
                try:
                    found = find_contact(r, me)
                except outreach.AiError:
                    raise
                except (RuntimeError, ValueError, requests.RequestException):  # nobody found there
                    found = {"searched": True}
                pipeline.update([r["id"]], found)
                r = pipeline.find(pipeline.rows(), r["id"])
            if r["contact"].get("email") and r["contact"].get("checked", True):
                if writer and not r["draft"]:
                    pipeline.update([r["id"]], {"draft": outreach.write(r, me)})
                ready += 1
            trouble = 0
        except outreach.AiError:  # one odd answer is passed over, two in a row mean that the AI does not work right now
            trouble += 1
            if trouble == 2:
                raise
    if not ready and not run["stop"]:
        raise RuntimeError("No email could be prepared. Add a contact or a website to the companies you like most, then try again.")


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
    save("seen.json", {"runs": [*before[-1:], today], "jobs": {k: days for k, days in jobs.items() if days[1] >= month_ago}})
    return new


def report(results: list[dict], sources: dict) -> str:
    """The new jobs as Markdown, for a terminal, an email or an AI app."""
    day, tidy, label = date.today(), lambda s: s.replace("[", "(").replace("]", ")"), finder.site_name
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

def do_people(topic: str, years: int, people: int = 20, who: str = "") -> list[dict]:
    cache, key = load("papers.json", {}), load("keys.json", {}).get("openalex_key") or os.environ.get("OPENALEX_KEY", "")
    try:
        found = researchers.find(topic, years, people, key, cache, lambda line: run.update(step=line), who=who)
    finally:
        save("papers.json", cache)
    save("people.json", {"topic": topic, "at": now(), "people": found})
    return found


def people_report(topic: str, people: list[dict]) -> str:
    out = [f"# {len(people)} people who publish on {topic}", ""]
    for i, p in enumerate(people, 1):
        where = ", ".join(filter(None, (p["where"], p["country"])))
        address = f"{p['email']} (printed on {p['email_from']['url']})" if p["email"] else "no address on the papers read"
        out += [f"{i}. {p['name']}" + (f", {where}" if where else "") + f". {p['label']}", f"   Email: {address}",
                *(f"   - {x['role']}, {x['date'][:4]}: [{x['title']}]({x['url']}). {x['did']}".rstrip() for x in p["papers"])]
    return "\n".join(out) + "\n"


def start(work, *args) -> bool:
    if not busy.acquire(blocking=False):
        return False
    run.update(active=True, step="Starting", error="", stop=False, what=work.__name__)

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


# ---------------- what the page can ask for ----------------

def checked(body: dict) -> tuple[dict, dict]:
    """The entry and the text, if this email may go out. `after` is how many were sent before, so a double click cannot send twice."""
    r = pipeline.find(pipeline.rows(), body["id"])
    text = pipeline.clean({"draft": {"subject": body.get("subject"), "body": body.get("body")}})["draft"]
    if body["after"] != len(r["sent"]):
        raise ValueError("This was already sent.")
    if left := pipeline.gaps(f"{text['subject']}\n{text['body']}"):
        raise ValueError(f"First replace {left[0]} with your own words.")
    if not text["body"]:
        raise ValueError("The email is empty.")
    if body["how"] == "gmail":
        if not load("keys.json", {}).get("gmail"):
            raise ValueError("Connect Gmail first.")
        if not r["contact"].get("email") or not text["subject"]:
            raise ValueError("Add a subject." if r["contact"].get("email") else "Add an address first.")
        if body.get("attach") and not you()["resume"]:
            raise ValueError("Your resume is no longer on the You page. Add it again, or send without it.")
    elif body["how"] not in ("browser", "linkedin"):
        raise ValueError("Send how?")
    return r, text


def send_now(body: dict) -> None:
    sync.catch_up()  # perhaps you sent it from another computer a moment ago
    send_email(body)


def send_email(body: dict) -> None:
    """Send it, or note that you sent it yourself."""
    with sending:
        r, text = checked(body)
        message_id = ""
        if body["how"] == "gmail":
            k, me = load("keys.json", {}), you()
            attach = store.DATA / "resume.pdf" if body.get("attach") else None
            message_id = mail.send(mail.build((me["name"], k["gmail"]), r["contact"]["email"], text["subject"], text["body"], [s["id"] for s in r["sent"] if s["id"]], attach,
                                              attach and me["resume"]["name"]), k["gmail"], k["gmail_password"])
        pipeline.record_sent(r["id"], text["subject"], text["body"], body["how"], message_id)


def schedule(body: dict) -> None:
    """Send it at the time in `on`, with the text you see now. Without a time it comes off the schedule, and the text stays."""
    with sending:
        if not body["on"]:
            if not pipeline.find(pipeline.rows(), body["id"]).get("later"):
                raise ValueError("It is no longer on the schedule. “What happened” below tells whether it was sent.")
            return pipeline.plan(body["id"], None)
        r, text = checked(body | {"how": "gmail"})
        on = datetime.fromisoformat(body["on"])
        if on <= datetime.now():
            raise ValueError("Pick a time that is still to come.")
        if on > datetime.now() + timedelta(days=92):
            raise ValueError("That is more than three months away. Check the year.")
        pipeline.plan(r["id"], {"on": on.isoformat(timespec="minutes"), "made": now(), "attach": bool(body.get("attach")), "by": sync.computer()}, draft=text)


def send_due() -> bool:
    """Send the scheduled email that has waited longest, if its time has come. False when something cannot go out right now."""
    well, me = True, sync.computer()

    def waiting():
        return sorted((r for r in pipeline.rows() if r.get("later") and r["later"]["on"] <= now()), key=lambda r: r["later"]["on"])
    if waiting() and not sync.catch_up():  # you may have taken it off the schedule on another computer
        return False
    for due in waiting():
        later, why = due["later"], ""
        late = datetime.now() - datetime.fromisoformat(later["on"]) > timedelta(hours=LATE_HOURS)
        if later.get("by", me) != me:  # the other computer sends it
            if not late:
                continue
            why = f"This was to go out on {pipeline.when(later['on'], date.min)} from your other computer, which was not heard of since. Look in your Sent folder before you send it again."
        elif later.get("started"):
            why = "Job Finder was stopped while it sent this. Look in your Sent folder before you send it again."
        elif late:
            why = f"This was to go out on {pipeline.when(later['on'], date.min)}. This computer was off or offline then, or Job Finder was not running."
        elif due["sent"]:  # a follow-up: they may have answered a minute ago
            try:
                check_answers()
            except Exception:  # without the inbox nobody knows, so this one waits. The next one may go
                well = False
                continue
        with sending:
            r = pipeline.find(pipeline.rows(), due["id"])
            if r.get("later") != later:  # you took it off, or they answered
                continue
            if why:
                pipeline.plan(r["id"], None, missed=why)
                continue
            pipeline.plan(r["id"], later | {"started": True})  # if the computer stops now, nobody knows whether it went out, so it must not go out again by itself
            try:
                send_email({"id": r["id"], "after": len(r["sent"]), "how": "gmail", "attach": later["attach"], **r["draft"]})
            except mail.Unreachable:
                pipeline.plan(r["id"], later)
                return False
            except Exception as e:
                pipeline.plan(r["id"], None, missed=str(e) or type(e).__name__)
        break
    return well


def send_on_time() -> None:
    """While the page runs: send what you scheduled, one email every 15 seconds."""
    while True:
        try:
            well = send_due()
        except Exception:  # one problem must not keep all later emails from going out
            traceback.print_exc()
            well = False
        time.sleep(15 if well else 60)


def check_answers() -> int:
    """Look in Gmail for answers, and for new people with a job, since the last look. Returns how many people wrote."""
    k, have, q = load("keys.json", {}), pipeline.rows(), form()
    if not k.get("gmail"):
        raise RuntimeError("Connect Gmail first.")
    ids = {s["id"] for r in have for s in r["sent"] if s["id"]}
    people = {r["contact"]["email"].lower() for r in have if r["contact"].get("email") and r["stage"] != "Not interested"}
    last = load("inbox.json", {}).get("at")
    since = date.fromisoformat(last[:10]) - timedelta(days=1) if last else date.today() - timedelta(days=30)
    stranger = you()["letters"] and (lambda sender, subject: sender != k["gmail"].lower() and pipeline.about_a_job(sender, subject, q))
    try:
        count = pipeline.take_answers(mail.answers(k["gmail"], k["gmail_password"], since, ids, people, stranger)) if ids or people or stranger else 0
    except RuntimeError as e:
        inbox["error"] = str(e)
        raise
    inbox.update(at=now(), error="")
    save("inbox.json", {"at": now()})
    return count


def look_after() -> None:
    """While the page runs: read the inbox every 15 minutes, and search once a day if you turned that on."""
    while True:
        sync.catch_up()  # another computer may have done both already
        with contextlib.suppress(RuntimeError):  # the page shows what went wrong
            if load("keys.json", {}).get("gmail"):
                check_answers()
        with contextlib.suppress(RuntimeError):
            if you()["daily"] and form()["roles"] and load("last.json", {}).get("at", "")[:10] < date.today().isoformat():
                start(do_search, form())
        time.sleep(15 * 60)


def save_you(changes: dict) -> None:
    out = {}
    for k, v in changes.items():
        kind = type(outreach.YOU.get(k))
        if k not in outreach.YOU or k == "resume" or not isinstance(v, kind):
            raise ValueError(f"Unknown field: {k}")
        out[k] = v.strip()[:3000] if kind is str else [str(x).strip()[:1000] for x in v if str(x).strip()] if kind is list else max(1, min(50, v)) if k == "goal" else v
    with store.changing("profile.json", {}) as me:
        me |= out


def save_resume(body: dict) -> None:
    file = store.DATA / "resume.pdf"
    if body.get("remove"):
        file.unlink(missing_ok=True)
        resume = None
    else:
        data = base64.b64decode(body["data"], validate=True)
        if not data.startswith(b"%PDF"):
            raise ValueError("Choose a PDF file.")
        store.DATA.mkdir(mode=0o700, exist_ok=True)
        file.write_bytes(data)
        file.chmod(0o600)
        resume = {"name": Path(str(body.get("name") or "Resume.pdf")).name[:100], "at": now()}
    with store.changing("profile.json", {}) as me:
        me["resume"] = resume


def connect(body: dict) -> dict:
    k = load("keys.json", {}) | {n: str(body[n]).strip() for n in KEYS if body.get(n) or n.endswith("_model") and n in body}
    for n in body.get("forget") or []:
        k.pop(n, None)
    if body.get("emailfinder_key") and not outreach.efv(k["emailfinder_key"], "credits"):
        raise ValueError("Email Finder Verifier did not accept this key. Copy it once more, or try again later.")
    ai = next((a for a in outreach.APIS if f"{a}_key" in body), "")
    if ai:  # so that a wrong key, an unknown model or an empty account shows up now, and not at the first email
        outreach.by_key(ai, "Answer with the word yes.", keys=k)
    name = Tracker(k.get("notion_token", ""), k.get("notion_database", "")).name if body.get("notion_token") or body.get("notion_database") else ""
    save("keys.json", k)
    if ai:
        save_you({"ai": ai})
    return {"tracker": name}


def connect_gmail(body: dict) -> None:
    k = {n: v for n, v in load("keys.json", {}).items() if not n.startswith("gmail")}
    if not body.get("forget"):
        address, password = str(body.get("address") or "").strip(), "".join(str(body.get("password") or "").split())
        if finder.addresses(address) != [address] or not password:
            raise ValueError("Fill in your Gmail address and the app password.")
        mail.check(address, password)
        k |= {"gmail": address, "gmail_password": password}
    save("keys.json", k)
    inbox.update(at="", error="")


def learn(id: str, find_out) -> None:
    """Let the AI or a website add something to one entry."""
    pipeline.update([id], find_out(pipeline.find(pipeline.rows(), id), you()))


def list_version() -> str:
    """Changes whenever the list would look different."""
    files = [store.DATA / n for n in (pipeline.FILE, "profile.json", "form.json")]
    return "-".join(str(f.stat().st_mtime_ns) if f.exists() else "0" for f in files) + f"-{date.today()}"


def the_list(asked: dict) -> dict:
    version = list_version()
    if asked.get("since") == version:
        return {"same": True}
    seen = pipeline.view(form(), you())
    return seen | {"version": version, "rows": [pipeline.light(r) for r in seen["rows"]]}


def entry(asked: dict) -> dict:
    r, me = pipeline.details(asked.get("id", ""), form()), you()
    return r | {"written": bool(r["draft"]), "draft": r["draft"] or outreach.draft(r, me)}


def funded(asked: dict) -> dict:
    """Startups that just raised money. The news is read at most every six hours."""
    had, countries = load("funded.json", {}), form()["countries"]
    if had.get("countries") != countries or datetime.now() - datetime.fromisoformat(had["at"]) > timedelta(hours=6):
        had = {"at": now(), "countries": countries, "startups": finder.sites.just_raised(countries)}
        save("funded.json", had)
    return had


def logo(site: str) -> str:
    """The address of a company's icon on its own website, looked up once."""
    known = load("logos.json", {})
    if site not in known and any(r["site"] == site for r in pipeline.rows()):
        try:
            found = outreach.logo(site)
        except requests.RequestException:  # perhaps this computer is offline: ask again another day
            return ""
        with store.changing("logos.json", {}) as known:
            known[site] = found
    return known.get(site, "")


def setup(asked: dict) -> dict:
    k, me = load("keys.json", {}), you()
    return {"form": DEFAULT_FORM | load("form.json", {}), "sources": finder.SOURCES, "connected": {n: bool(k.get(n)) for n in KEYS},
            "tracker": bool(k.get("notion_token") and k.get("notion_database")), "sync": sync.table().get("url", ""), "computer": sync.computer(),
            "country_sites": finder.country_sites(), "agencies": finder.sites.AGENCIES, "countries": sorted(([c["name"], iso] for iso, c in finder.COUNTRIES.items())),
            "currencies": finder.CURRENCIES, "you": me, "gmail": k.get("gmail", ""), "ais": outreach.ais(), "writer": outreach.ais().get(outreach.chosen_ai(me), ""),
            "searcher": outreach.ais().get(outreach.chosen_ai(me, web=True), ""), "stages": pipeline.STAGES,
            "models": {ai: [usual, k.get(f"{ai}_model", "")] for ai, (_, _, usual) in outreach.APIS.items()}}


GET = {"/api/setup": setup, "/api/pipeline": the_list, "/api/entry": entry, "/api/funded": funded,
       "/api/run": lambda asked: run | {"inbox": inbox, "sync": sync.status, "last": {k: v for k, v in load("last.json", {}).items() if k in ("at", "found", "new")}},
       "/api/sources": lambda asked: load("last.json", {}).get("sources", {}),
       "/api/people": lambda asked: load("people.json", {"topic": "", "at": "", "people": []}),
       "/api/prompt": lambda asked: {"prompt": outreach.prompt(pipeline.find(pipeline.rows(), asked.get("id", "")), you())}}

POST = {"/api/update": lambda b: pipeline.update(b["ids"], b["changes"]), "/api/add": lambda b: {"id": pipeline.add(b)["id"]}, "/api/send": send_now, "/api/schedule": schedule,
        "/api/contact": lambda b: learn(b["id"], find_contact), "/api/write": lambda b: learn(b["id"], lambda r, me: {"draft": outreach.write(r, me)}),
        "/api/you": save_you, "/api/read": lambda b: save_you(outreach.read_resume(b["text"], you())), "/api/resume": save_resume, "/api/connect": connect, "/api/gmail": connect_gmail,
        "/api/sync": lambda b: sync.disconnect() if b.get("forget") else {"came": sync.connect(str(b.get("notion_token") or "").strip() or load("keys.json", {}).get("notion_token", ""))},
        "/api/answers": lambda b: {"answered": check_answers()}, "/api/stop": lambda b: run.update(stop=True)}


def begin(path: str, body: dict) -> bool | None:
    """Start work that goes on in the background. None: no such work."""
    if path == "/api/search":
        q = finder.clean(body)
        if ok := start(do_search, q):
            save("form.json", q)
        return ok
    if path == "/api/people":
        topic, years, who = str(body.get("topic") or "").strip()[:500], int(body.get("years") or 2), str(body.get("who") or "")
        if not topic or not 1 <= years <= 20 or who not in researchers.KINDS:
            raise ValueError("Say what you are researching.")
        return start(do_people, topic, years, 20, who)
    if path == "/api/save":
        return start(do_save, body["ids"])
    return start({"/api/bring": do_bring_in, "/api/prepare": do_prepare}[path]) if path in ("/api/bring", "/api/prepare") else None


class Page(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, code=200, kind="application/json; charset=utf-8", **headers):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for name, value in ({"Content-Type": kind, "Content-Length": str(len(data)), "Cache-Control": "no-store"} | headers).items():
            self.send_header(name, value)
        # Nothing from outside may run here, and no website may put this page in a frame and trick you into pressing Send.
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' https: data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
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
        url = urlsplit(self.path)
        if file := FILES.get("/index.html" if url.path == "/" else url.path):
            return self.send(file.read_bytes(), kind=KINDS[file.suffix])
        asked = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path == "/logo":
                icon = logo(asked.get("site", ""))
                return self.send(b"", 302 if icon else 404, Location=quote(icon, safe=":/?&=%#+,;@!$()*~"), **{"Cache-Control": "max-age=86400"})
            self.send(GET[url.path](asked) if url.path in GET else {"error": "Not found"}, 200 if url.path in GET else 404)
        except (ValueError, RuntimeError) as e:
            self.send({"error": str(e)}, 400)

    def do_POST(self):
        if not self.local():
            return
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self.send({"error": "JSON only"}, 415)
        size, most = int(self.headers.get("Content-Length") or 0), 15_000_000 if self.path == "/api/resume" else 200_000
        if size > most:
            self.close_connection = True
            return self.send({"error": "That is too large."}, 413)
        try:
            body = json.loads(self.rfile.read(size))
            if self.path in POST:
                self.send({"ok": True} | (POST[self.path](body) or {}))
                return sync.wake.set()
            ok = begin(self.path, body)
            if ok is None:
                return self.send({"error": "Not found"}, 404)
            self.send({"ok": True} if ok else {"error": "Something is already running. Wait until it is done."}, 200 if ok else 409)
        except KeyError as e:
            self.send({"error": f"Missing: {e}"}, 400)
        except (ValueError, TypeError, AttributeError, RuntimeError, OSError, NotionError) as e:
            self.send({"error": str(e)}, 400)


# ---------------- the command line ----------------

def pipeline_report(seen: dict) -> str:
    """The pipeline as Markdown: what needs you, then everything that is under way."""
    day = date.today()
    out = [f"# Your pipeline, {day.day} {day:%B %Y}", "", f"{seen['today']['sent']} of {seen['today']['goal']} sent today."]
    titles = {"needs": "Needs you", "scheduled": "Scheduled", "talking": "Talking", "waiting": "Waiting for an answer", "apply": "To apply", "new": "New"}
    for group, title in titles.items():
        rows = sorted((r for r in seen["rows"] if r["group"] == group), key=pipeline.best_first)
        if rows:
            out += ["", f"## {title} ({len(rows)})", ""]
        for r in rows[:30]:
            who = " ".join(filter(None, (r["contact"].get("name"), r["contact"].get("email") and f"<{r['contact']['email']}>")))
            facts = [r["stage"], who, r["fit"] and f"fit {r['fit']}", r["next"]["text"]]
            out.append(f"- {r['id']}: {', '.join(filter(None, (r['company'], r['role'])))}. {'. '.join(filter(None, facts))}.")
        if len(rows) > 30:
            out.append(f"- and {len(rows) - 30} more: add --json to see all")
    return "\n".join(out) + "\n"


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
    r = commands.add_parser("researchers", help="print who publishes on a topic, with their papers and the email addresses on them",
                            description="Prints who publishes on a topic, what kind of researcher they probably are, their papers, and the email addresses they print on them. "
                                        "People with an address come first, best match first. Takes about 5 minutes, because the paper sites ask programs to wait between papers.")
    r.add_argument("topic", help='a few words or a sentence, like "LLM inference"')
    r.add_argument("--years", type=int, default=2, help="papers from the last so many years (2)")
    r.add_argument("--people", type=int, default=20, help="how many people (20)")
    r.add_argument("--who", choices=[k for k in researchers.KINDS if k], default="", help="only PhD students and postdocs, professors and group leads, or people at companies")
    s = commands.add_parser("pipeline", help="print the applications you follow and what needs you today")
    s.add_argument("--json", action="store_true", help="everything about every entry, as JSON")
    fields = ", ".join([*pipeline.LONGEST, "contact {name, role, email, from, profile}", "people [like contact]", "recruiter (true or false)", "paper {title, url}", "draft {subject, body}", "remind {on, what}"])
    a = commands.add_parser("add", help="add one company or job to the pipeline")
    a.add_argument("entry", type=json.loads, help=f'JSON like \'{{"company": "Acme", "role": "AI engineer"}}\'. Fields: {fields}')
    u = commands.add_parser("update", help="change one entry of the pipeline")
    u.add_argument("id", help="the id that the pipeline command prints")
    u.add_argument("changes", type=json.loads, help=f'JSON like \'{{"stage": "Applied"}}\'. Stages: {", ".join(pipeline.STAGES)}. Fields: stage, {fields}')
    return p.parse_args()


def run_command(a: argparse.Namespace) -> str:
    if a.command == "researchers":
        if not a.topic.strip():
            raise ValueError("Say what you are researching.")
        return people_report(a.topic, do_people(a.topic, a.years, a.people, a.who))
    if a.command == "pipeline":
        seen = pipeline.view(form(), you())
        return json.dumps(seen["rows"], ensure_ascii=False, indent=1) if a.json else pipeline_report(seen)
    if a.command == "add":
        return f"Added, id {pipeline.add(a.entry)['id']}.\n"
    if a.command == "update":
        pipeline.update([a.id], a.changes)
        return "Saved.\n"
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
    (store.DATA / "new-jobs.md").write_text(text, encoding="utf-8")
    return text


if __name__ == "__main__":
    args = command_line()
    if args.command:
        if args.command in ("daily", "researchers"):
            print("Working. This can take several minutes.", file=sys.stderr, flush=True)
        try:
            with contextlib.redirect_stdout(sys.stderr):  # the readers' own messages are not part of the answer
                answer = run_command(args)
        except (ValueError, RuntimeError, NotionError, requests.RequestException) as e:
            sys.exit(f"Stopped: {e}")
        sys.stdout.reconfigure(encoding="utf-8")
        print(answer)
        sys.exit()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Page)
    except OSError:
        sys.exit(f"Port {PORT} is in use. If Job Finder is already running, open http://127.0.0.1:{PORT}")
    for work in (look_after, send_on_time, sync.keep):
        threading.Thread(target=work, daemon=True).start()
    print(f"Job Finder is running at http://127.0.0.1:{PORT}  (Ctrl+C to stop)", flush=True)
    if not os.environ.get("NO_BROWSER"):
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
