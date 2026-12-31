"""Talks to Notion. A Tracker is a table of jobs that you made yourself: it only gets new rows, and what is in it is never edited."""
from __future__ import annotations

import re
import time
from urllib.parse import quote, urlencode

import requests

from finder import keys

API = "https://api.notion.com/v1"


class NotionError(Exception):
    status = 0


class Unreachable(NotionError):
    """The same request may work a minute later."""


def shown(p: dict) -> str:
    """What a cell shows."""
    v = p.get(p["type"])
    if p["type"] in ("title", "rich_text"):
        return "".join(t["plain_text"] for t in v or [])
    if p["type"] in ("select", "status", "date"):
        return (v or {}).get("start" if p["type"] == "date" else "name") or ""
    return v if isinstance(v, str) else ""


class Notion:
    LOST = "Notion can't find the table. Take it out of the trash in Notion again, or disconnect and connect again to get a new one."

    def __init__(self, token: str, tries: int = 6, timeout: int = 60):
        self.http, self.tries, self.timeout = requests.Session(), tries, timeout
        self.http.headers.update({"Authorization": f"Bearer {token}", "Notion-Version": "2026-12-01"})
        self.began = ""  # the time at Notion when it first answered

    def call(self, method: str, path: str, **kw) -> dict:
        for attempt in range(self.tries):
            try:
                r = self.http.request(method, API + path, timeout=self.timeout, **kw)
            except requests.RequestException:
                raise Unreachable("Could not reach Notion. Are you online?") from None
            if r.status_code not in (429, 529) or attempt == self.tries - 1:
                break
            time.sleep(float(r.headers.get("Retry-After") or 2 ** attempt))
        if r.ok:
            self.began = self.began or r.headers.get("Date", "")
            return r.json()
        hint = {401: "Notion rejected the token. It may have expired: make a new one, and connect again in Settings.", 404: self.LOST}.get(r.status_code)
        try:
            detail = r.json().get("message", "")
        except ValueError:
            detail = ""
        problem = (Unreachable if r.status_code == 429 or r.status_code >= 500 else NotionError)(hint or f"Notion error {r.status_code}: {detail[:300]}")
        problem.status = r.status_code
        raise problem

    def every(self, path: str, columns: tuple | list = (), **body):
        """Every result, page after page. Of a row, Notion only sends the columns that it is asked for."""
        asked = urlencode([("filter_properties", c) for c in columns], quote_via=quote)
        while True:
            page = self.call("POST", path, params=asked, json={"page_size": 100, **body})
            yield from page["results"]
            if not page.get("next_cursor"):
                return
            body["start_cursor"] = page["next_cursor"]


class Tracker(Notion):
    LOST = "Notion can't find that database. Open the table itself as a full page and copy that link."

    def __init__(self, token: str, database: str):
        found = re.findall(r"[0-9a-f]{32}", (database or "").split("?")[0].replace("-", ""))
        if not token or not found:
            raise NotionError("Add your Notion token and the link to your tracker database.")
        super().__init__(token)
        db = self.call("GET", f"/databases/{found[-1]}")
        self.name = "".join(t["plain_text"] for t in db.get("title", [])) or "Untitled"
        self.source = db["data_sources"][0]["id"]
        self.columns = self.call("GET", f"/data_sources/{self.source}")["properties"]
        self.title = next(n for n, c in self.columns.items() if c["type"] == "title")

    def rows(self, *only: str):
        """Every row as {column: text}, or only these columns. The title column is always called Company."""
        for row in self.every(f"/data_sources/{self.source}/query", [n for n in only or self.columns if n in self.columns]):
            texts = {n: shown(p) for n, p in row["properties"].items()}
            yield texts | {"Company": texts.get(self.title, "")}

    def existing(self) -> tuple[set[str], set[str]]:
        """(keys of every job in the tracker, whatever its stage; their links)."""
        seen, links = set(), set()
        for r in self.rows(self.title, "Position", "Link"):
            seen |= keys(r["Company"], r.get("Position", ""), r.get("Link", ""))
            links.add(r.get("Link", ""))
        return seen, links - {""}

    def _stage(self, stage: str) -> str:
        """The tracker's own word for a stage: new ones are never added to it."""
        column = self.columns.get("Stage", {})
        theirs = {o["name"].lower(): o["name"] for o in (column.get(column.get("type")) or {}).get("options", [])}
        near = {"Contacted": "applied", "Replied": "applied", "Not interested": "discard"}.get(stage, "")
        return theirs.get(stage.lower()) or theirs.get(near) or "Found"

    def add(self, job: dict) -> None:
        values = {"Company": job["company"] or "Not stated", "Position": job["title"], "Stage": self._stage(job.get("stage", "Found")), "Link": job["url"],
                  "Location": job["location"], "Pay": job["pay"], "Experience asked": job["experience"], "Posted": job["posted"],
                  "Source": job["source"], "Notes": job["notes"], "Email": job.get("email")}
        if "Position" not in self.columns:
            values[self.title] = f"{job['title']}, {values['Company']}"
        elif self.title != "Company":
            values[self.title] = values["Company"]
        props = {n: v for n, value in values.items() if value and n in self.columns and (v := self._value(n, str(value)))}
        self.call("POST", "/pages", json={"parent": {"type": "data_source_id", "data_source_id": self.source}, "properties": props})

    def _value(self, column: str, value: str) -> dict | None:
        kind = self.columns[column]["type"]
        if kind in ("title", "rich_text"):
            return {kind: [{"text": {"content": value[:2000]}}]}
        if kind in ("url", "email"):
            return {kind: value}
        if kind == "date":
            return {"date": {"start": value}}
        if kind == "select":
            return {"select": {"name": value.replace(",", " ")[:100]}}
        if kind == "status" and value in {o["name"] for o in self.columns[column]["status"]["options"]}:
            return {"status": {"name": value}}
        return None
