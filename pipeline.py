"""The applications you follow: the stage of each one, who to write to, what was sent and what to do next.

One row is one job, or one company, researcher or recruiter you added. They are all in data/pipeline.json.
A job that came through a recruiter says so in the name of its company: "Acme (via Some Agency)".
"""
from __future__ import annotations

import functools
import hashlib
import re
import secrets
from datetime import date, datetime, timedelta

import finder
import store

FILE = "pipeline.json"
STAGES = ["Found", "To apply", "Applied", "Contacted", "Replied", "Interview", "Offer", "No answer", "Rejected", "Not interested"]
GROUPS = {"Found": "new", "To apply": "apply", "Applied": "waiting", "Contacted": "waiting", "Replied": "talking", "Interview": "talking",
          "Offer": "talking"}  # the other stages are closed
FOLLOW_UPS = (4, 8)  # days to wait before the first and the second follow-up; there is no third
REMINDER = (7,)  # a researcher gets a single one
CHECK_IN = 30  # days without a word after which a recruiter should hear from you again
LONGEST = {"company": 200, "role": 300, "url": 2000, "site": 300, "location": 300, "pay": 200, "experience": 100, "source": 100, "about": 3000,
           "hints": 1000, "notes": 10_000, "liked": 2000, "ideas": 2000}  # the last two: what you found interesting in a paper, and your own ideas about it
CONTACT = ("name", "role", "email", "profile", "from", "note")
HEAVY = ("about", "sent", "log", "draft", "reply", "seen", "notes", "liked", "ideas", "papers")  # only sent to the page for the row that is open


def stamp() -> str:
    return datetime.now().isoformat(timespec="seconds")


def rows() -> list[dict]:
    return store.load(FILE, [])


def changing():
    return store.changing(FILE, [])


def new(**given) -> dict:
    now = stamp()
    return {"id": secrets.token_hex(4), "stage": "Found", **dict.fromkeys(LONGEST, ""), "posted": None, "contact": {}, "draft": None, "remind": None,
            "unread": False, "sent": [], "log": [], "created": now, "updated": now} | given


def through(company: str) -> str:
    """The recruiter in "Acme (via Some Agency)"."""
    m = re.search(r"\(via ([^()]+)\)", company)
    return m[1].strip() if m else ""


def agency(name: str) -> str:
    """The same for "CodeRound" and "CodeRound AI", and for "Enter" and "Enter Recruitment"."""
    return finder.plain(re.sub(r"\b(recruit\w*|staffing|talent|consult\w*|hr|ai)\b", "", name, flags=re.I)) or finder.plain(name)


def find(among: list[dict], id: str) -> dict:
    row = next((r for r in among if r["id"] == id), None)
    if not row:
        raise ValueError("That entry is no longer there.")
    return row


def keys(r: dict) -> set[str]:
    """What makes two rows the same. A company without a role is one entry, and so is a researcher."""
    if r.get("paper"):
        return {(r["contact"].get("email") or r["contact"].get("bad") or r["id"]).lower()}
    return finder.keys(r["company"], r["role"], r["url"]) | (set() if r["role"] else {finder.plain(r["company"])})


def untouched(r: dict) -> bool:
    """Only a search result so far: nobody did anything with it."""
    return r["stage"] == "Found" and r["updated"] == r["created"]


def old_news(r: dict) -> bool:
    """Nobody looked at it for a month, and the ad is old by now."""
    return untouched(r) and r["created"] < (date.today() - timedelta(days=30)).isoformat()


def writable(stage: str) -> bool:
    """Whether a scheduled email still makes sense: they did not answer, and you are not done with them."""
    return GROUPS.get(stage) in ("new", "apply", "waiting")


# ---------------- people and their addresses ----------------

_HIRING = r"careers?|jobs?|hr|hiring|hire|talents?|recruit\w*|people|join(us)?|resumes?|cvs?|apply|applications?|work(withus)?"
_DESK = re.compile(rf"(tech|campus)?({_HIRING}|contact(us)?|info|hello|hi|hey|e?mail|team|office|admin|support|help|care|services?|customer|sales|business|enquir\w+|inquir\w+|quer(y|ies)|connect"
                   r"|reach(us)?|ask|general|media|press|pr|marketing|partners?|investors?|privacy|grievance|dpo|legal|compliance|security|billing|accounts?|finance|feedback|community|social"
                   r"|operations|ops|no)(team|desk|acquisition|ops|support|care|services?|connect|office|india|global|reply)?|in|us|uk|india|global|acquisition|reply|it|tech|engineering|campus")


def shared(email: str) -> bool:
    """Whether this is an inbox of the company, like careers@ or contact.in@, and not the one of a person."""
    parts = [p for p in re.split(r"[._+\-\d]+", email.partition("@")[0].lower()) if p]
    return bool(parts) and all(_DESK.fullmatch(p) for p in parts)


def hiring(email: str) -> bool:
    """Whether the people who hire read this inbox."""
    return shared(email) and bool(re.search(_HIRING, email.partition("@")[0].lower()))


_A_JOB = re.compile(r"\b(jobs?|roles?|positions?|openings?|opportunit(y|ies)|vacanc(y|ies)|hiring|shortlist\w*|candidat\w+|recruit\w*|resume|cv|jd)\b", re.I)
_PROGRAM = re.compile(r"(no|not)[-_.]?reply|notif|alert|news|mailer|digest|updates|marketing|automat|bounce", re.I)
_RECEIPT = re.compile(r"(?=.*\bappl)(?=.*\b(thanks?|received|submitted|confirm\w*|acknowledg\w*|sent)\b)", re.I)
_PRIVATE = re.compile(r"(gmail|googlemail|outlook|hotmail|live|yahoo|ymail|rediffmail|icloud|proton|protonmail|zohomail)\.")


def about_a_job(sender: str, subject: str, q: dict) -> bool:
    """Whether an email from somebody you do not follow is about a job for you: a person writes about one, or it is about an interview."""
    if _RECEIPT.search(subject):  # a program confirms that you applied
        return False
    if re.search(r"\binterview", subject, re.I):
        return True
    if _PROGRAM.search(sender.partition("@")[0]) or shared(sender) and (not hiring(sender) or re.search(r"\bappl", subject, re.I)):
        return False
    return bool(_A_JOB.search(subject) or q["roles"] and finder.title_ok(subject, q))


def _of_stranger(m: dict, have: list[dict]) -> dict | None:
    """The entry that an email from somebody new belongs to: where you applied at their company, or else a new one. None when you said no to them before."""
    (local, _, at), about = m["from"].partition("@"), finder.words(m["subject"])
    program, private = _PROGRAM.search(local), _PRIVATE.match(at)

    def named(r):  # hiring tools send invitations from an address of their own
        name = finder.client_name(r["company"])
        return bool(name and re.search(r"\binterview", m["subject"], re.I) and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", f"{m['name']} {m['subject']}"))

    theirs = [r for r in have if not r.get("paper") and ((r["contact"].get("email") or "").lower() == m["from"] or not private and (r["site"] == at or finder.website(r["company"], at)) or named(r))]
    if any(r.get("recruiter") and r["stage"] == "Not interested" for r in theirs):
        return None
    fits = lambda r: (bool(r["role"]) and finder.words(r["role"]) <= about, GROUPS.get(r["stage"]) in ("waiting", "talking"), bool(r.get("applied")), r["updated"])  # noqa: E731
    row = max((r for r in theirs if r["stage"] != "Not interested" and any(fits(r)[:3])), key=fits, default=None)
    if not row:
        firm = m["from"] if private else re.sub(r"(\.(co|com|org|net|ac))?\.\w+$", "", at).split(".")[-1].capitalize()  # "hr.acme.co.in" -> "Acme"
        id = hashlib.sha256(m["id"].encode()).hexdigest()[:8]  # the same on every computer that reads this inbox, so that they make one entry together
        row = new(id=id, company=(private or program) and m["name"] or firm, recruiter=True, stage="Contacted", source="Your Gmail", notes=f"Wrote to you: {m['subject']}")
        have.append(row)
    if not row["contact"].get("email") and not program:
        if row["contact"].get("name"):
            row["people"] = [*row.get("people", []), row["contact"]]
        row["contact"] = {"name": m["name"], "email": m["from"], "from": "their email to you", "checked": True}
    return row


_NOT_A_NAME = re.compile(r"^(hr|the|team|talent|careers?|jobs?|hiring|recruit\w*|people|founders?|hello|info|contact)$", re.I)


def first_name(name: str) -> str:
    """"Dr. Jane Doe" -> "Jane". A team has no first name."""
    parts = [w for w in re.split(r"[\s,]+", name) if w and not re.fullmatch(r"(dr|prof|mr|ms|mrs)\.?", w, re.I)]
    return parts[0] if parts and not any(_NOT_A_NAME.match(w) for w in parts[:2]) else ""


def _greet(draft: dict, was: dict, now: dict) -> dict:
    """A written email greets the person it goes to now."""
    if any(was.get(k) == now.get(k) for k in ("name", "email")):
        return draft
    return draft | {"body": re.sub(r"^(Hi|Hello|Hey|Dear)\b[^,\n]{0,60},", lambda m: f"{m[1]} {first_name(now.get('name', '')) or 'there'},", draft["body"])}


# ---------------- what comes in ----------------

def add_found(jobs: list[dict]) -> list[dict]:
    """Put search results into the pipeline and return the new ones. What is already there stays as it is, so a job you said no to never comes back."""
    with changing() as have:
        known = set().union(*map(keys, have))
        have[:] = [r for r in have if not old_news(r)]
        fresh = []
        for j in jobs:
            same = finder.keys(j["company"], j["title"], j["url"])
            if not same & known:
                known |= same
                stated, site = {k: "" if j[k].startswith("Not ") else j[k] for k in ("pay", "experience")}, finder.site_name(j["source"])
                fresh.append(new(company=j["company"] or "Company not stated", role=j["title"], url=j["url"], site=j["site"], location=j["location"], **stated,
                                 posted=j["posted"], source=site, hints=j["notes"], about=j["about"], log=[{"at": stamp(), "what": f"Found on {site}"}],
                                 contact={"email": j["email"], "from": j["url"], "checked": True} if j["email"] else {}))
        have += fresh
    return fresh


def add(given: dict) -> dict:
    """One company, job or researcher that you add yourself."""
    given = clean(given)
    if not given.get("company"):
        raise ValueError("Which company?")
    row = new(source="Added by you", stage="To apply", log=[{"at": stamp(), "what": "Added"}]) | given
    with changing() as have:
        if hit := next((r for r in have if keys(r) & keys(row)), None):
            raise ValueError(f"Already in your pipeline, under {hit['stage']}.")
        have.append(row)
    return row


_THEIR_STAGES = {"wishlist": "To apply", "saved": "To apply", "emailed": "Contacted", "interviewing": "Interview", "no response": "No answer", "ghosted": "No answer",
                 "declined": "Rejected", "discard": "Not interested", "discarded": "Not interested", "archived": "Not interested"} | {s.lower(): s for s in STAGES}


def bring_in(table: list[dict]) -> int:
    """Take over the rows of a tracker, given as {column: text}. Rows you already work on here are left alone. Returns how many came in."""
    came = 0
    with changing() as have:
        known = {k: r for r in have for k in keys(r)}
        for t in table:
            get = lambda column: (t.get(column) or "").strip()  # noqa: B023, E731
            link = lambda column: v if (v := get(column)).startswith(("https://", "http://")) else ""  # noqa: B023, E731
            if not get("Company"):
                continue
            name, _, role = get("Contact").partition(",")
            first, *others = finder.addresses(get("Email")) or [""]
            contact = {"name": name.strip(), "role": role.strip(), "email": first, "profile": link("Contact profile"), "from": "your Notion tracker", "checked": True}
            notes = "\n".join(filter(None, (get("Notes"), others and "More addresses: " + ", ".join(others))))
            theirs = {"stage": _THEIR_STAGES.get(get("Stage").lower(), "Found"), "contact": {k: v for k, v in contact.items() if v} if name or first or contact["profile"] else {},
                      "notes": notes[:LONGEST["notes"]], "priority": get("Priority"), "applied": get("Applied on") or None}
            row = new(company=get("Company"), role=get("Position"), url=link("Link"), location=get("Location"), posted=get("Posted")[:10] or None, source=get("Source"),
                      **{k: "" if v.startswith("Not ") else v for k, v in (("pay", get("Pay")), ("experience", get("Experience asked")))},
                      site=finder.website(get("Company"), f"{first.partition('@')[2]} {get('Notes')}"),
                      log=[{"at": stamp(), "what": "Brought in from Notion"}], **theirs)
            if hit := next((known[k] for k in keys(row) if k in known), None):
                if untouched(hit):  # the tracker knows more
                    hit |= theirs | {"site": hit["site"] or row["site"], "updated": stamp(), "log": hit["log"] + row["log"]}
                    came += 1
                continue
            known |= dict.fromkeys(keys(row), row)
            have.append(row)
            came += 1
    return came


# ---------------- changes ----------------

def domain(link: str) -> str:
    """"https://www.Acme.com/jobs" -> "acme.com"."""
    host = re.sub(r"^(https?://)?(www\.)?", "", link.strip().lower()).split("/")[0].split("?")[0]
    if host and not re.fullmatch(r"[\w-]+(\.[\w-]+)+", host):
        raise ValueError(f"“{link}” is not a website address. It looks like example.com.")
    return host


def _person(given: dict) -> dict:
    c = {f: " ".join(str(given.get(f) or "").split())[:500] for f in CONTACT}
    if c["email"] and finder.addresses(c["email"]) != [c["email"]]:
        raise ValueError(f"“{c['email']}” is not an email address.")
    if c["profile"] and not c["profile"].startswith(("http://", "https://")):
        c["profile"] = "https://" + c["profile"]
    return {f: x for f, x in c.items() if x} | ({"checked": given.get("checked") is not False} if c["email"] else {})


def clean(changes: dict) -> dict:
    """Checked changes. Raises ValueError with a message for the page."""
    out = {}
    for k, v in changes.items():
        if k in LONGEST:
            out[k] = v = str(v or "").strip()[:LONGEST[k]]
            if k == "site":
                out[k] = domain(v)
            elif k == "url" and v and not v.startswith(("http://", "https://")):
                raise ValueError("The job link must start with https://")
        elif k == "stage":
            if v not in STAGES:
                raise ValueError(f"Unknown stage: {v}. Use one of these: {', '.join(STAGES)}.")
            out[k] = v
        elif k == "contact":
            out[k] = _person(v)
        elif k == "people":  # who else there is to write to
            out[k] = [p for x in (v or [])[:8] if (p := _person(x))]
        elif k == "paper":  # the one that the email to a researcher is about
            out[k] = v and {f: str(v[f])[:500] for f in ("title", "url")}
        elif k == "papers":  # all of theirs that were found
            out[k] = [{f: str(x.get(f) or "")[:LONGEST["about"]] for f in ("title", "url", "pdf", "date", "role", "about")} for x in (v or [])[:8]]
        elif k == "draft":
            out[k] = v and {"subject": " ".join(str(v.get("subject") or "").split())[:300], "body": str(v.get("body") or "").strip()[:20_000]}
        elif k == "remind":
            if v:
                try:
                    datetime.fromisoformat(v["on"])
                except (KeyError, TypeError, ValueError):
                    raise ValueError("Pick a date.") from None
            out[k] = v and {"on": v["on"], "what": str(v.get("what") or "").strip()[:200]}
        elif k in ("unread", "skip", "searched", "recruiter"):
            out[k] = bool(v)
        else:
            raise ValueError(f"Unknown field: {k}. Use: {', '.join([*LONGEST, 'stage', 'contact', 'people', 'recruiter', 'paper', 'draft', 'remind', 'unread', 'skip'])}.")
    return out


def update(ids: list[str], changes: dict) -> None:
    changes = clean(changes)
    with changing() as have:
        picked = [find(have, i) for i in ids]
        if changes.keys() & {"draft", "contact"} and any(r.get("later") for r in picked):  # what goes out is what you saw when you scheduled it
            raise ValueError("This email is scheduled. Take it off the schedule first.")
        for r in picked:
            _move(r, changes)
            if r["draft"] and "contact" in changes:
                r["draft"] = _greet(r["draft"], r["contact"], changes["contact"])
            r |= changes | {"updated": stamp()}


def _move(r: dict, changes: dict) -> None:
    """What a change brings with it. Taking a move back within two minutes leaves no trace."""
    stage, now = changes.get("stage", r["stage"]), datetime.now()
    if changes.get("skip"):
        r["later"] = None
    if stage != r["stage"] or changes.get("skip") or changes.get("remind"):
        r["missed"] = None
    if stage == r["stage"]:
        return
    last = r["log"][-1] if r["log"] else {}
    if last.get("was") == stage and (now - datetime.fromisoformat(last["at"])).total_seconds() < 120:
        r["log"].pop()
        r["later"] = r.get("later") or last.get("later")
        if last["what"] == "Applied":
            r["applied"] = None
    else:
        r["log"].append({"at": stamp(), "what": stage, "was": r["stage"]})
        if stage == "Applied":
            r["applied"] = stamp()
        if r.get("later") and not writable(stage):
            r["log"][-1]["later"], r["later"] = r["later"], None
        r["remind"] = None  # an interview date means nothing once there is an offer
    r["unread"] = stage == "Replied"


def plan(id: str, later: dict | None, **more) -> None:
    """Put the email of this entry on the schedule, or take it off. `later` holds when it goes out, when you decided that, and whether your resume goes along."""
    with changing() as have:
        find(have, id).update({"later": later, "missed": None, "updated": stamp()} | more)


def record_sent(id: str, subject: str, body: str, how: str, message_id: str = "") -> None:
    with changing() as have:
        r = find(have, id)
        who, made = r["contact"].get("name") or r["contact"].get("email") or "them", (r.get("later") or {}).get("made")
        r["log"].append({"at": stamp(), "what": f"Follow-up {len(r['sent'])} to {who}" if r["sent"] and not r.get("recruiter") else f"Wrote to {who}"})
        r["sent"].append({"at": stamp(), "to": r["contact"].get("email") or r["contact"].get("profile", ""), "subject": subject, "body": body, "how": how, "id": message_id}
                         | ({"made": made} if made else {}))
        r |= {"draft": None, "remind": None, "later": None, "missed": None, "updated": stamp(),
              "stage": "Contacted" if r["stage"] in ("Found", "To apply", "No answer") else r["stage"]}


def take_answers(messages: list[dict]) -> int:
    """File what arrived in the inbox under the right rows. Returns how many people wrote."""
    answered, week_ago = 0, (date.today() - timedelta(days=7)).isoformat()
    with changing() as have:
        for m in messages:
            if m["kind"] == "offer":  # what came before the last week, you have answered yourself by now
                r = None if m["at"] < week_ago or any(m["id"] in r.get("seen", []) for r in have) else _of_stranger(m, have)
            else:
                hit = [r for r in have if any(s["id"] and s["id"] in m["refs"] for s in r["sent"])]
                theirs = [r for r in have if (r["contact"].get("email") or "").lower() == m["from"] and r["stage"] != "Not interested"]
                r = hit[0] if hit else max(theirs, key=lambda r: (bool(r["sent"]), r["updated"]), default=None)
            if not r or m["id"] in r.get("seen", []):
                continue
            r["seen"] = [*r.get("seen", []), m["id"]]
            who, now = r["contact"].get("name") or m["from"], stamp()
            if m["kind"] == "bounce":
                bad = r["contact"].pop("email", "")
                r["contact"].pop("note", None)
                r["contact"] |= {"bad": bad}
                r["sent"] = r["sent"][:-1]
                if r["stage"] == "Contacted" and not r["sent"]:
                    r["stage"] = "To apply"
                r["log"].append({"at": now, "what": f"The email to {bad} came back: that address does not work"})
            elif m["kind"] == "away":
                r["away"] = now
                r["log"].append({"at": now, "what": f"{who} is away (automatic answer)"})
            else:
                answered += 1
                r |= {"unread": True, "remind": r["remind"] if r["stage"] == "Interview" else None, "reply": {"at": m["at"], "from": m["from"], "text": m["text"], "id": m["id"]}}
                if m.get("on", "") >= now[:10]:
                    r |= {"stage": "Interview", "remind": {"on": m["on"], "what": "Interview"}}
                    r["log"].append({"at": now, "what": f"{who} invited you for {when(m['on'], date.min)}"})
                else:
                    r["stage"] = r["stage"] if GROUPS.get(r["stage"]) == "talking" else "Replied"
                    r["log"].append({"at": now, "what": f"{who} {'wrote to you' if m['kind'] == 'offer' else 'answered'}"})
            if r.get("later") and m["kind"] != "away":
                r["later"] = None
                r["log"].append({"at": now, "what": "Cancelled the scheduled email"})
            r["updated"] = now
    return answered


# ---------------- what it means today ----------------

def when(on: str, today: date) -> str:
    day, hour = date.fromisoformat(on[:10]), int(on[11:13] or 0)
    clock = f" at {hour % 12 or 12}:{on[14:16]} {'AM' if hour < 12 else 'PM'}" if len(on) > 10 else ""
    near = {0: "today", 1: "tomorrow", -1: "yesterday"}.get((day - today).days)
    return (near or f"{day.day} {day:%b}" + (f" {day.year}" if day.year != today.year else "")) + clock


def waits(r: dict) -> tuple[int, ...]:
    """Days to wait before each follow-up."""
    return REMINDER if r.get("paper") else FOLLOW_UPS


def gaps(text: str) -> list[str]:
    """[Parts] of a draft that only you can write."""
    return re.findall(r"\[[A-Za-z][^\]\n]{2,}\](?!\()", text)


def next_step(r: dict, today: date, follow_ups: bool = True) -> tuple[str, str, bool]:
    """(kind, text, whether it waits for you). The page and the command line show the same."""
    if r["unread"]:
        return "answer", "Answer them", True
    if r.get("later"):
        return "scheduled", "Going out now" if r["later"].get("started") else f"Goes out {when(r['later']['on'], today)}", False
    if r.get("missed"):
        return "missed", "Was not sent", True
    if r["remind"]:
        on, what = r["remind"]["on"], r["remind"]["what"]
        left = (date.fromisoformat(on[:10]) - today).days
        if r["stage"] == "Interview":
            return "interview", "How did it go?" if left < 0 else f"Interview {when(on, today)}", left <= 1
        if left > 0 or what:
            return "remind", f"{what or 'Later:'} {when(on, today)}" if left > 0 else what, left <= 0
        kind, text, _ = next_step(r | {"remind": None}, today, follow_ups)  # put off until today: it is back with whatever it was waiting for
        return kind, text, True
    stage, contact = r["stage"], r["contact"]
    if r.get("recruiter") and GROUPS.get(stage) in ("waiting", "talking"):
        on = date.fromisoformat(max([r["created"], *(x["at"] for x in r["log"])])[:10]) + timedelta(days=CHECK_IN)
        return ("follow", "Check in", True) if follow_ups and on <= today else ("wait", f"Check in {when(on.isoformat(), today)}" if follow_ups else "Waiting for them", False)
    if stage in ("Found", "To apply"):
        if contact.get("bad") and not contact.get("email"):
            return "contact", "Address is wrong", True
        if contact.get("email") and not r.get("skip"):
            if gaps(r["draft"]["body"]) if r["draft"] else r.get("paper") and not (r.get("liked") and r.get("ideas")):  # these parts of the first version are yours
                return "send", "Finish the email", True
            return "send", "Email written" if contact.get("checked", True) else "Check the address", False
        return "apply", "Get in touch" if r.get("recruiter") else "Apply" if stage == "To apply" else "Apply or skip", False
    if stage in ("Applied", "Contacted"):
        done = len(r["sent"]) - 1
        if done < 0:
            return "wait", "Waiting for an answer", False
        if done >= len(waits(r)) or not follow_ups or r.get("skip"):
            return "wait", "No answer yet", False
        on = date.fromisoformat(max(r["sent"][-1]["at"], r.get("away") or "")[:10]) + timedelta(days=waits(r)[done])
        return ("follow", "Follow-up ready", True) if on <= today else ("wait", f"Follow up {when(on.isoformat(), today)}", False)
    return {"Replied": ("wait", "Waiting for them", False), "Interview": ("interview", "Add the date", True),
            "Offer": ("offer", "Decide on the offer", True)}.get(stage, ("", "", False))


_words = functools.lru_cache(maxsize=5000)(finder.words)
_SENIOR = re.compile(r"\b(senior|sr|lead|staff|principal|head|manager|director|architect|iii|iv)\b", re.I)


def fit(r: dict, q: dict, cfg: dict, today: date) -> tuple[int | None, list]:
    """How well a job fits your search, 0 to 100, and why. A reason is [good, text]: True, False, or None when the ad does not say."""
    if not r["role"] or r.get("paper") or not q["roles"]:
        return None, []
    why, years, total = [], q["years"], 0

    def count(points, good, text):
        nonlocal total
        total += points
        why.append([good, text])
    wanted = next((w for w in q["roles"] if _words(w) <= _words(r["role"])), None)
    if not wanted:
        count(10, False, "The title is not one of your roles")
    elif years is not None and years < 5 and (senior := _SENIOR.search(r["role"])):
        count(25, False, f"The title says “{senior[0].lower()}”")
    else:
        count(40, True, f"The title fits “{wanted}”")
    asks = re.search(r"\d+", r["experience"])
    if not asks or years is None:
        count(15, None, "Does not say how many years it asks for" if not asks else f"Asks for {r['experience']} years")
    else:
        more = int(asks[0]) - years
        count(25 if more <= 0 else 10 if more <= 1 else 0, more <= 0, f"Asks for {r['experience']} years, you have {years:g}")
    low, high = finder.filters.salary_lpa({"salary_text": r["pay"]}, cfg)
    if high is None:
        count(8, None, "Does not state the pay")
    else:
        least = q["min_salary"] or 0
        count(15 if (low or high) >= least else 12 if high >= least else 0, high >= least, f"Pays {r['pay']}")
    age = (today - date.fromisoformat(r["posted"])).days if r["posted"] else None
    if age is None:
        count(3, None, "Does not say when it was posted")
    else:
        count(10 if age <= 3 else 6 if age <= 14 else 0, age <= 14, f"Posted {age} days ago" if age > 1 else "Posted today" if age < 1 else "Posted yesterday")
    if r["contact"].get("email"):
        count(10, True, "You have an address to write to")
    elif r["contact"].get("name"):
        count(6, True, "You know who to write to")
    marked = {"High": 100, "Medium": 70, "Low": 30}.get(r.get("priority"))
    if marked:  # your own judgement counts double
        why.insert(0, [marked > 50, f"{r['priority']} priority in your Notion tracker"])
        total = round((2 * marked + total) / 3)
    return total, why


def _wrote(have: list[dict]) -> dict[str, dict]:
    """{address: the row in which you wrote to it, or scheduled an email to it}."""
    return {r["contact"]["email"].lower(): r for r in have if r.get("later")} | {s["to"].lower(): r for r in have for s in r["sent"]}


def ways(have: list[dict]) -> list[list]:
    """[how you got in, applications, interviews], the way with the most interviews first."""
    out = {}
    for r in have:
        done = {x.get("was") for x in r["log"]} | {r["stage"]}
        met = bool(done & {"Interview", "Offer"})
        tried = r["role"] and (r.get("applied") or r["sent"] or GROUPS.get(r["stage"]) in ("waiting", "talking") or r["stage"] in ("No answer", "Rejected"))
        if not r.get("paper") and (met if r.get("recruiter") else tried or met):  # writing to a recruiter is no application yet
            way = out.setdefault("Recruiters" if r.get("recruiter") or through(r["company"]) else "Emails to people" if r["sent"] else r["source"] or "Not noted", [0, 0])
            way[0] += 1
            way[1] += met
    return sorted(([name, *n] for name, n in out.items()), key=lambda w: (-w[2], -w[1]))


def best_first(r: dict) -> tuple:
    """What you added yourself, then what fits best, then what was posted last."""
    return r["source"] != "Added by you", -(r["fit"] or 0), -date.fromisoformat(r["posted"] or "1970-01-01").toordinal()


def view(q: dict, you: dict) -> dict:
    """Every row with its fit, its next step and its group, and how today is going."""
    have, today = rows(), date.today()
    cfg, wrote, day = finder.jobber_cfg(q, {q["currency"]: 1}), _wrote(have), today.isoformat()
    recruiters = {agency(r["company"]): r["id"] for r in have if r.get("recruiter")}
    out, sent, planned, decided = [], 0, 0, 0
    for r in have:
        kind, text, due = next_step(r, today, you["follow_ups"])
        if kind == "send" and (r["contact"]["email"].lower() in wrote):
            kind, text = "apply", "Already wrote to them"
        out.append(r | {"fit": fit(r, q, cfg, today)[0], "next": {"kind": kind, "text": text}, "due": due, "written": bool(r["draft"]), "shared": shared(r["contact"].get("email", "")),
                        "via": recruiters.get(agency(through(r["company"])), "")})
        first, applied = r["sent"][0] if r["sent"] else r.get("later") or {}, (r.get("applied") or "").startswith(day)
        sent += applied or first.get("at", "").startswith(day)
        planned += not r["sent"] and first.get("made", "").startswith(day)
        # What is left for today counts by the day you pressed the button: 20 emails that go out at 8 by themselves are yesterday's work.
        decided += applied or (first.get("made") or first.get("at", "")).startswith(day)
    left = max(0, you["goal"] - decided)
    written = sorted((r for r in out if r["next"]["text"] == "Email written"), key=lambda r: (not r["due"], best_first(r)))
    if you["one_line"] or you["proudest"]:  # the best ones, as many as are left for today: the others wait, so that the list stays short
        best = {}
        for r in written:
            best.setdefault(r["contact"]["email"].lower(), r)  # two jobs with the same person make one email
        for r in list(best.values())[:left]:
            r["next"]["text"], r["due"] = "Ready to send", True
    else:  # nothing to say about you yet
        for r in written:
            r["next"]["text"] = "Write an email"
    for r in out:
        r["group"] = "needs" if r["due"] else "scheduled" if r["next"]["kind"] == "scheduled" else GROUPS.get(r["stage"], "closed")
    return {"rows": out, "ways": ways(have), "today": {"goal": you["goal"], "sent": sent, "planned": planned, "left": left, "ready": sum(r["next"]["text"] == "Ready to send" for r in out)}}


def light(r: dict) -> dict:
    return {k: v for k, v in r.items() if k not in HEAVY}


def details(id: str, q: dict) -> dict:
    """One row with what its panel needs beyond the list."""
    have, today = rows(), date.today()
    r = find(have, id)
    agent = agency(through(r["company"]))
    # A recruiter often names the company only later: the same title through the same recruiter may be a job that you have already.
    same = [{k: o[k] for k in ("id", "role", "stage", "company")} for o in have if o is not r and (
        finder.client(o["company"]) == finder.client(r["company"]) != "" or agent and agency(through(o["company"])) == agent and finder.words(o["role"]) == finder.words(r["role"]))]
    earlier = _wrote([o for o in have if o is not r]).get((r["contact"].get("email") or "-").lower())
    return r | {"why": fit(r, q, finder.jobber_cfg(q, {q["currency"]: 1}), today)[1], "same_company": same,
                "wrote_before": earlier and {"id": earlier["id"], "company": earlier["company"], "role": earlier["role"], "planned": not earlier["sent"],
                                             "at": earlier["sent"][0]["at"] if earlier["sent"] else earlier["later"]["on"]}}
