"""One list on all your computers, through a table in your own Notion.

Every computer goes on working with the files in its own data folder, so nothing gets slower and it also works offline. What is new here goes to Notion, and
what is new in Notion comes in. Notion answers late at times, and cannot tell that a row changed while you save it. So every row carries the names of its
last versions, like a small git history, and data/sync.json keeps the last versions themselves. That tells who changed what, and who did not know of what.
"""
from __future__ import annotations

import contextlib
import json
import secrets
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import pipeline
import store
from notion import Notion, NotionError, Unreachable, shown
from store import load, save

FILE = "sync.json"
COMPUTER = Path(__file__).parent / ".computer"  # not in data/, which people copy to another computer
EVERY = 30  # seconds between two looks

TITLE, DATA, SETTINGS = "Job Finder", "Job Finder data", "settings"
_TEXT = {"rich_text": {}}
_COLORS = ("orange", "yellow", "blue", "purple", "green", "pink", "green", "gray", "red", "gray")  # the same as on the page
COLUMNS = {"Company": {"title": {}}, "Role": _TEXT, "Stage": {"select": {"options": [{"name": s, "color": c} for s, c in zip(pipeline.STAGES, _COLORS, strict=True)]}},
           "Contact": _TEXT, "Location": _TEXT, "Pay": _TEXT, "Link": {"url": {}}, "Notes": _TEXT, DATA: _TEXT}
HINT = ("Job Finder keeps this table the same as the list on your computers. You can change Stage and Notes here too. Change everything else in Job Finder, and "
        "add new companies there. The last column holds the whole entry: please leave it as it is.")
FILES = {"profile.json": ("resume", "ai"), "form.json": (), "last.json": ()}  # and what stays here: another computer has neither the PDF nor the same AI

status = {"at": "", "error": "", "left": 0}  # for the page
wake = threading.Event()  # something changed here: do not wait for the next look
_turn = threading.Lock()
_memory = {"since": None, "refused": {}}  # up to when all changes in Notion are here, and the entries that Notion did not take, with the reason


def computer() -> str:
    """A name for this computer. A scheduled email goes out from the one on which you scheduled it."""
    if not COMPUTER.exists():
        COMPUTER.touch()
    name, _, file = COMPUTER.read_text(encoding="utf-8").partition(" ")
    if file != (this := str(COMPUTER.stat().st_ino)):  # new, or a copy of the whole folder: that must not pass for the first computer, or both send
        name = secrets.token_hex(4)
        COMPUTER.write_text(f"{name} {this}", encoding="utf-8")
    return name


def table() -> dict:
    """{"id", "url", "made"} of the table that your computers share. Empty when you do not use one."""
    k = load("keys.json", {})
    return (k.get("sync") or {}) if k.get("notion_token") else {}


# ---------------- who changed what ----------------

def merged(base: dict, mine: dict, theirs: dict) -> dict:
    """One entry out of two versions that both come from `base`. Where both changed the same thing, the version that was saved last counts."""
    last, nothing, out = mine if mine.get("updated", "") > theirs.get("updated", "") else theirs, object(), {}
    for k in theirs | mine:
        was, m, t = (x.get(k, nothing) for x in (base, mine, theirs))
        if m in (was, t):
            v = t
        elif t == was:
            v = m
        elif isinstance(m, list) and isinstance(t, list) and theirs["id"] != SETTINGS:  # what happened and what was sent: nothing gets lost
            was = was if isinstance(was, list) else []
            gone, noted = [x for x in was if x not in m or x not in t], [x["what"] for x in m if isinstance(x, dict) and "what" in x and x not in was]
            more = [x for x in t if x not in m and not (isinstance(x, dict) and x.get("what") in noted)]  # both noted the same answer from the inbox
            v = sorted((x for x in m + more if x not in gone), key=lambda x: x.get("at", "") if isinstance(x, dict) else "")
        else:
            v = last.get(k, nothing)
        if v is not nothing:
            out[k] = v
    if out.get("later"):
        planned = mine if out["later"] == mine.get("later") else theirs
        if not pipeline.writable(out["stage"]) or len(out["sent"]) > len(planned["sent"]):  # on the other computer they answered, or you wrote already
            out |= {"later": None, "log": [*out["log"], {"at": pipeline.stamp(), "what": "Cancelled the scheduled email"}]}
    return out


def _is_known(known: dict, revs: list[str]) -> bool:
    """It came from here, or this answer of Notion is older than our last change. Without a page, we never heard whether our own row arrived."""
    return bool(known.get("page")) and revs[-1] in known["revs"]


def _there(known: dict) -> dict | None:
    """The entry as it is in Notion. None when that is not certain: then it goes there once more."""
    return known["past"].get(known["at"]) if known and known.get("at") == known["revs"][-1] else None


def _add(known: dict, revs: list[str], entry: dict) -> dict:
    """One version more, at the end. The names of the last 50 are enough to know an old answer, and the last 5 versions to see who changed what."""
    past = {k: v for k, v in known.get("past", {}).items() if k != revs[-1]} | {revs[-1]: entry}
    return {"revs": list(dict.fromkeys([r for r in known.get("revs", []) if r != revs[-1]] + revs))[-50:], "past": dict(list(past.items())[-5:])}


def take_over(have: list[dict], agreed: dict, pulled: list[tuple[str, list[str], dict]], whole: bool) -> list[str]:
    """Put what Notion has into the list. `pulled` holds (page, names of its versions, entry). Returns the pages there that nobody needs any more.

    `agreed` is {id: {"page": its page, "revs": every version known here, "past": the last ones, "at": the one in Notion, "sending": the one without an answer}}.
    """
    away, seen = [], {}
    here = {r["id"]: r for r in have}
    same = {k: r for r in have if r["id"] != SETTINGS for k in pipeline.keys(r)}
    for page, revs, entry in pulled:
        id = entry["id"]
        known, mine = agreed.get(id, {}), here.get(id)
        seen.setdefault(id, set()).add(page)
        if _is_known(known, revs):
            if whole and revs[-1] != known["at"]:  # an old version is back, because a change got to Notion long after it was sent
                known["at"] = None
            continue
        if not mine and not known:
            twin = next((same[k] for k in pipeline.keys(entry) if k in same and same[k]["id"] in here), None)
            if twin and (pipeline.untouched(twin) or pipeline.untouched(entry)):  # two computers found the same job: the one that you worked on stays
                if pipeline.untouched(entry) and (not pipeline.untouched(twin) or twin["id"] < id):
                    away.append(page)
                    continue
                have.remove(here.pop(twin["id"]))
                away += [p for p in [agreed.pop(twin["id"], {}).get("page")] if p]
        if mine:
            base = next((v for rev, v in reversed(known.get("past", {}).items()) if rev in revs), {})  # the last version that both sides knew
            new = merged(base, mine, entry)
            mine.clear()
            mine.update(new)
        elif pipeline.old_news(entry):
            agreed.pop(id, None)
            away.append(page)
            continue
        else:
            mine = here[id] = dict(entry)
            have.append(mine)
        if id != SETTINGS:
            same |= dict.fromkeys(pipeline.keys(mine), mine)
        agreed[id] = {"page": page, "at": revs[-1] if not known or known["revs"][-1] in revs else None} | _add(known, revs, entry)  # None: they did not know our last version
    for id in seen.keys() & agreed.keys():
        pages = seen[id] | {agreed[id]["page"]}
        if len(pages) > 1:  # saved twice, because an answer of Notion got lost. Every computer goes on with the same one
            agreed[id] |= {"page": min(pages), "at": None}
            away += pages - {min(pages)}
    if whole:
        for id in agreed.keys() - seen.keys():  # deleted in Notion: that is fine for a search result. Anything else goes there again
            del agreed[id]
            if id in here and id != SETTINGS and pipeline.untouched(here[id]):
                have.remove(here.pop(id))
    for id in agreed.keys() - here.keys():
        *_, gone = agreed[id]["past"].values()
        if not pipeline.old_news(gone):  # the file here was put back to an older one
            have.append(dict(gone))
        else:
            away += [p for p in [agreed.pop(id).get("page")] if p]
    return away


def _settings() -> dict:
    """What you filled in on the You and Find pages, as one more entry."""
    return {"id": SETTINGS} | {f"{file}/{k}": v for file, own in FILES.items() for k, v in load(file, {}).items() if k not in own}


def _put_settings(entry: dict) -> None:
    for file in FILES:
        had, new = load(file, {}), {k.removeprefix(file + "/"): v for k, v in entry.items() if k.startswith(file + "/")}
        if had | new != had:
            with store.changing(file, {}) as now:
                now |= new


# ---------------- the table in Notion ----------------

def _rich(text: str, size: int = 1000) -> list[dict]:
    """Notion takes 2000 characters at once, and counts an emoji as two."""
    return [{"text": {"content": text[i:i + size]}} for i in range(0, len(text), size)]


def _cells(r: dict, revs: list[str]) -> dict:
    whole = {DATA: {"rich_text": _rich(json.dumps({"revs": revs} | r, separators=(",", ":")), 2000)}}  # json writes an emoji as \u..., so here every character counts once
    if r["id"] == SETTINGS:
        return whole | {"Company": {"title": _rich("Your settings in Job Finder. Please keep this row.")}}
    who = ", ".join(filter(None, (r["contact"].get("name"), r["contact"].get("email"))))
    texts = {"Role": r["role"], "Contact": who, "Location": r["location"], "Pay": r["pay"], "Notes": r["notes"]}
    return {"Company": {"title": _rich(r["company"])}, "Stage": {"select": {"name": r["stage"]}}, "Link": {"url": r["url"][:2000] or None},
            **{name: {"rich_text": _rich(text)} for name, text in texts.items()}, **whole}


def _place(database: str, source: str, made: str) -> dict:
    return {"id": source, "url": f"https://www.notion.so/{database.replace('-', '')}", "made": made}


def _find(api: Notion) -> dict | None:
    """The table, if this Notion has one. Two computers that connected at the same moment may both have made one: then all use the older one."""
    found = [d for d in api.every("/search", filter={"property": "object", "value": "data_source"}) if DATA in d.get("properties", {}) and not d.get("in_trash")]
    d = min(found, key=lambda d: (d["created_time"], d["id"]), default=None)
    return d and _place(d["parent"]["database_id"], d["id"], d["created_time"])


def _make(api: Notion) -> dict:
    """A table that only you see, until you share it in Notion."""
    db = api.call("POST", "/databases", json={"parent": {"type": "workspace", "workspace": True}, "title": _rich(TITLE), "description": _rich(HINT),
                                              "initial_data_source": {"properties": COLUMNS}})
    source = db["data_sources"][0]["id"]
    with contextlib.suppress(NotionError, LookupError, ValueError):  # only for the looks: hides the last column
        columns, [view, *_] = api.call("GET", f"/data_sources/{source}")["properties"], api.call("GET", "/views", params={"database_id": db["id"]})["results"]
        api.call("PATCH", f"/views/{view['id']}", json={"configuration": {"type": "table", "properties": [{"property_id": columns[c]["id"], "visible": c != DATA} for c in COLUMNS]}})
    return _place(db["id"], source, db["created_time"])


def _agreed(to: dict) -> dict:
    had = load(FILE, {})
    return had["entries"] if had.get("table") == to["id"] else {}


def _notion(**how) -> Notion:
    return Notion(load("keys.json", {})["notion_token"], **how)


# ---------------- both directions ----------------

def pull(**how) -> None:
    """Take over what changed in Notion since the last look. The first look after a start reads the whole table."""
    if not _turn.acquire(timeout=how.get("timeout", -1)):
        raise Unreachable("Notion is slow right now.")
    try:
        if not (to := table()):
            return
        api, since, agreed, pulled, by_hand = _notion(**how), _memory["since"], _agreed(to), [], []
        only = {"filter": {"timestamp": "last_edited_time", "last_edited_time": {"on_or_after": since}}} if since else {}
        for row in api.every(f"/data_sources/{to['id']}/query", (DATA, "Stage", "Notes"), sorts=[{"timestamp": "created_time", "direction": "ascending"}], **only):
            cells = {name: shown(p) for name, p in row["properties"].items()}
            try:
                entry = json.loads(cells[DATA])
                id, revs = entry["id"], entry.pop("revs")
            except (ValueError, KeyError, TypeError):  # not a row of this app
                continue
            pulled.append((row["id"], revs, entry))
            by_hand.append((id, revs[-1], cells["Stage"], cells["Notes"]))
        if agreed and not since and not pulled:  # else the list here would be emptied too
            raise NotionError(api.LOST)
        ids, away = {r["id"] for r in pipeline.rows()} | {SETTINGS}, []
        if not since or agreed.keys() - ids or any(page != agreed.get(entry["id"], {}).get("page") or not _is_known(agreed[entry["id"]], revs) for page, revs, entry in pulled):
            with pipeline.changing() as jobs:
                have = [_settings(), *jobs]
                away = take_over(have, agreed, pulled, not since)
                _put_settings(have.pop(0))
                jobs[:] = have
            save(FILE, {"table": to["id"], "entries": agreed})
        now = {r["id"]: r for r in pipeline.rows()}
        for id, rev, stage, notes in by_hand:  # what you changed in Notion itself
            there = _there(agreed.get(id, {}))
            if there and id in now and agreed[id]["at"] == rev:
                both, changes = (there, now[id]), {}
                if stage in pipeline.STAGES and stage not in [r.get("stage") for r in both]:
                    changes["stage"] = stage
                if notes.split() not in [r.get("notes", "").split() for r in both]:
                    changes["notes"] = notes
                if changes:
                    pipeline.update([id], changes)
        # Notion rounds the time of a change down to the minute, and may show it a little later
        _memory["since"] = (parsedate_to_datetime(api.began) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    finally:
        _turn.release()
    for page in away:
        with contextlib.suppress(NotionError):  # then the next look at the whole table finds it again
            api.call("PATCH", f"/pages/{page}", json={"in_trash": True})


def push() -> None:
    """Send what is new or different here, what you worked on first. In small turns, so that an email never waits long for its look at Notion."""
    while True:
        with _turn:
            if not (to := table()):
                return
            api, agreed, refused = _notion(), _agreed(to), _memory["refused"]
            new = [r for r in [_settings(), *sorted(pipeline.rows(), key=pipeline.untouched)]
                   if len(r) > 1 and r != _there(agreed.get(r["id"], {})) and r != refused.get(r["id"], (None,))[0]]
            status["left"] = len(new)
            if not new:
                return
            try:
                for r in new[:10]:
                    _send(api, to, agreed, r)
            finally:
                save(FILE, {"table": to["id"], "entries": agreed})


def _send(api: Notion, to: dict, agreed: dict, r: dict) -> None:
    known, page = agreed.get(r["id"], {}), agreed.get(r["id"], {}).get("page")
    again = known.get("sending")
    rev = again if again and known["past"].get(again) == r else secrets.token_hex(4)
    known |= _add(known, [rev], r) | {"sending": rev}
    agreed[r["id"]] = known  # noted first, because the answer may get lost
    row = {"properties": _cells(r, known["revs"])}
    _memory["refused"].pop(r["id"], None)
    try:
        if page:
            try:
                api.call("PATCH", f"/pages/{page}", json=row | {"in_trash": False})
            except NotionError as e:
                if e.status not in (400, 404):
                    raise
                page = None  # that row is gone for good
        page = page or api.call("POST", "/pages", json=row | {"parent": {"type": "data_source_id", "data_source_id": to["id"]}})["id"]
    except NotionError as e:
        if e.status != 400:
            raise
        _memory["refused"][r["id"]] = r, f"Notion did not take “{r.get('company', 'your settings')}”. {e}"  # the others must not wait for this one
        return
    del known["sending"]
    known |= {"page": page, "at": rev}


def catch_up() -> bool:
    """Before an email goes out: take over quickly what your other computers did. False when Notion does not answer right now."""
    try:
        pull(tries=1, timeout=8)
    except Unreachable:
        return False
    except NotionError:  # the next regular look tells the page
        pass
    return True


def _use_the_older() -> None:
    """Notion needs a while until its search finds a new table, so a second computer may have made one more."""
    to = table()
    if _memory["since"] is None or datetime.now(timezone.utc) - datetime.fromisoformat(to["made"]) < timedelta(minutes=15):
        found = _find(_notion())
        if found and (found["made"], found["id"]) < (to["made"], to["id"]):
            save("keys.json", load("keys.json", {}) | {"sync": found})
            _memory["since"] = None


def look() -> None:
    """Both directions, once."""
    _use_the_older()
    pull()
    push()
    status.update(at=pipeline.stamp(), error=next((why for _, why in _memory["refused"].values()), ""))


def keep() -> None:
    """While the page runs: look twice a minute, and right after you changed something."""
    while True:
        wait = EVERY
        try:
            if table():
                look()
        except NotionError as e:
            status["error"], wait = str(e), 60
        except Exception:  # one problem must not stop it for good
            traceback.print_exc()
            wait = 60
        wake.wait(wait)
        time.sleep(2)  # so that several changes go together
        wake.clear()


# ---------------- on and off ----------------

def connect(token: str) -> int:
    """Use the table that this Notion has, or make one. Returns how many entries came in. What is only here follows in the background."""
    api = Notion(token)
    to, k, before = _find(api) or _make(api), load("keys.json", {}), len(pipeline.rows())
    if not k.get("notion_token"):
        k.pop("notion_database", None)  # left over from a tracker that you disconnected: new jobs must not go there again
    with pipeline.changing() as have:
        for r in have:
            if r.get("later"):
                r["later"].setdefault("by", computer())
    _start_over()
    save("keys.json", k | {"notion_token": token, "sync": to})
    pull()
    wake.set()
    return max(0, len(pipeline.rows()) - before)


def disconnect() -> None:
    """Your list stays here and in Notion, but they no longer follow each other."""
    save("keys.json", {n: v for n, v in load("keys.json", {}).items() if n not in ("notion_token", "notion_database", "sync")})
    _start_over()
    (store.DATA / FILE).unlink(missing_ok=True)


def _start_over() -> None:
    with _turn:
        _memory.update(since=None, refused={})
        status.update(at="", error="", left=0)
