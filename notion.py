"""Writes jobs to a Notion database. Only adds rows: never edits rows, columns or stages."""
from __future__ import annotations

import re
import time

import requests

from finder import keys

API = "https://api.notion.com/v1"


class NotionError(Exception):
    pass


class Tracker:
    def __init__(self, token: str, database: str):
        found = re.findall(r"[0-9a-f]{32}", (database or "").split("?")[0].replace("-", ""))
        if not token or not found:
            raise NotionError("Add your Notion token and the link to your tracker database.")
        self.http = requests.Session()
        self.http.headers.update({"Authorization": f"Bearer {token}", "Notion-Version": "2026-12-01"})
        db = self._call("GET", f"/databases/{found[-1]}")
        self.name = "".join(t["plain_text"] for t in db.get("title", [])) or "Untitled"
        self.source = db["data_sources"][0]["id"]
        self.columns = self._call("GET", f"/data_sources/{self.source}")["properties"]
        self.title = next(n for n, c in self.columns.items() if c["type"] == "title")

    def _call(self, method, path, **kw):
        for attempt in range(6):
            try:
                r = self.http.request(method, API + path, timeout=60, **kw)
            except requests.RequestException as e:
                raise NotionError(f"Could not reach Notion: {type(e).__name__}") from None
            if r.status_code not in (429, 529):
                break
            time.sleep(float(r.headers.get("Retry-After") or 2 ** attempt))
        if r.ok:
            return r.json()
        hint = {401: "Notion rejected the token. It may have expired.",
                404: "Notion can't find that database. Open the table itself as a full page and copy that link."}.get(r.status_code)
        try:
            detail = r.json().get("message", "")
        except ValueError:
            detail = ""
        raise NotionError(hint or f"Notion error {r.status_code}: {detail[:300]}")

    def existing(self) -> tuple[set[str], set[str]]:
        """(keys of every job in the tracker, whatever its stage; their links)."""
        fields = [n for n in {self.title, "Position", "Link"} if n in self.columns]
        seen, links, cursor = set(), set(), None
        while True:
            page = self._call("POST", f"/data_sources/{self.source}/query", params=[("filter_properties", f) for f in fields],
                              json={"page_size": 100, **({"start_cursor": cursor} if cursor else {})})
            for row in page["results"]:
                p = row["properties"]
                text = lambda n: "".join(t["plain_text"] for t in (p.get(n) or {}).get((p.get(n) or {}).get("type"), []) or [])  # noqa: E731
                link = (p.get("Link") or {}).get("url") or ""
                seen |= keys(text(self.title), text("Position"), link)
                links.add(link)
            cursor = page.get("next_cursor")
            if not cursor:
                return seen, links - {""}

    def add(self, job: dict) -> None:
        values = {"Company": job["company"] or "Not stated", "Position": job["title"], "Stage": "Found", "Link": job["url"],
                  "Location": job["location"], "Pay": job["pay"], "Experience asked": job["experience"], "Posted": job["posted"],
                  "Source": job["source"], "Notes": job["notes"], "Email": job.get("email")}
        if "Position" not in self.columns:
            values[self.title] = f"{job['title']}, {values['Company']}"
        elif self.title != "Company":
            values[self.title] = values["Company"]
        props = {n: v for n, value in values.items() if value and n in self.columns and (v := self._value(n, str(value)))}
        self._call("POST", "/pages", json={"parent": {"type": "data_source_id", "data_source_id": self.source}, "properties": props})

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
