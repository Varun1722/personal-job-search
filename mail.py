"""Sends from your own Gmail, notices answers and people who write to you about a job, and reads the alerts of job sites.

It signs in with an app password: 16 letters that Google makes for one program, which you can delete at any
time. Nothing is ever sent unless you press Send or Schedule on the page.
"""
from __future__ import annotations

import contextlib
import email
import html
import imaplib
import re
import smtplib
import ssl
from datetime import date, datetime, timezone
from email.message import EmailMessage
from email.policy import default
from email.utils import formataddr, formatdate, make_msgid, parsedate_to_datetime
from pathlib import Path
from urllib.parse import unquote
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup, NavigableString, Tag

REFUSED = "Gmail did not accept that. Use an app password (16 letters), not your normal password, and check the address."
_HEADERS = "FROM SENDER DATE SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES AUTO-SUBMITTED X-AUTOREPLY PRECEDENCE X-FAILED-RECIPIENTS LIST-ID LIST-UNSUBSCRIBE"
# Job sites also send jobs by email, even those that turn programs away: who sends them, and what the link to a job looks like there.
ALERTS = {
    "LinkedIn": ("jobalerts-noreply@linkedin.com", r"linkedin\.com/(?:comm/)?jobs/view/[\w-]+"),
    "Indeed": ("indeed.com", r"indeed\.com/(?:v3/|rc/clk|pagead/clk|viewjob)\S*"),
    "Naukri": ("naukri.com", r"naukri\.com/job-listings-[\w-]+"),
    "Hirist": ("hirist.com", r"hirist\.\w+/j/[\w-]+"),
    "Instahyre": ("instahyre.com", r"instahyre\.com/job-[\w-]+"),
    "Cutshort": ("cutshort.io", r"cutshort\.io/job/[\w-]+"),
    "Wellfound": ("wellfound.com", r"wellfound\.com/(?:company/[\w-]+/)?jobs/\d[\w-]*"),
    "Foundit": ("foundit.in", r"foundit\.in/job/[\w-]+"),
}


class Unreachable(RuntimeError):
    """Nothing was sent, and the same email may work in a minute."""


def _smtp(address: str, password: str) -> smtplib.SMTP_SSL:
    # Without a name, Python looks up the name of this computer. That takes 5 seconds on a Mac, and the name ends up in every email.
    s = smtplib.SMTP_SSL("smtp.gmail.com", 465, local_hostname="localhost", timeout=30, context=ssl.create_default_context())
    try:
        s.login(address, password)
    except smtplib.SMTPException as e:
        s.close()
        if getattr(e, "smtp_code", 0) >= 500:
            raise RuntimeError(REFUSED) from None
        raise Unreachable("Gmail is busy right now. Nothing was sent. Try again in a minute.") from None
    return s


def _imap(address: str, password: str) -> imaplib.IMAP4_SSL:
    box = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30, ssl_context=ssl.create_default_context())
    try:
        box.login(address, password)
    except imaplib.IMAP4.error:
        box.shutdown()
        raise RuntimeError(REFUSED) from None
    return box


def check(address: str, password: str) -> None:
    """Raises RuntimeError when Gmail refuses. Sends nothing."""
    try:
        with _smtp(address, password), _imap(address, password):
            pass
    except OSError as e:
        raise RuntimeError(f"Could not reach Gmail: {type(e).__name__}") from None


def build(sender: tuple[str, str], to: str, subject: str, body: str, earlier: list[str], attach: Path | None = None, attach_as: str = "") -> EmailMessage:
    """One email. `earlier` are the message ids of the thread, oldest first."""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = formataddr(sender), to, subject
    m["Date"], m["Message-ID"] = formatdate(localtime=True), make_msgid(domain=sender[1].split("@")[1])
    if earlier:
        m["In-Reply-To"], m["References"] = earlier[-1], " ".join(earlier)
    m.set_content(body)
    m.add_alternative(f'<div dir="ltr">{html.escape(body, quote=False)}</div>'.replace("\n", "<br>"), subtype="html")  # as Gmail itself sends it
    if attach:
        m.add_attachment(attach.read_bytes(), maintype="application", subtype="pdf", filename=attach_as or attach.name)
    return m


def send(message: EmailMessage, address: str, password: str) -> str:
    """Send it and return its message id."""
    try:
        s = _smtp(address, password)
    except OSError as e:
        raise Unreachable(f"Could not reach Gmail: {type(e).__name__}. Nothing was sent.") from None
    try:
        s.send_message(message)
    except smtplib.SMTPRecipientsRefused:
        raise RuntimeError("Gmail says that address does not exist. Nothing was sent.") from None
    except smtplib.SMTPResponseException as e:  # a clear no. From 400 to 499 it means: not now
        raise (Unreachable if 400 <= e.smtp_code < 500 else RuntimeError)(f"Gmail did not take the email: {e.smtp_error.decode(errors='replace')[:200]}") from None
    except (smtplib.SMTPException, OSError):
        raise RuntimeError("The connection to Gmail broke off. Look in your Sent folder before you send it again.") from None
    finally:
        with contextlib.suppress(OSError):  # it is sent by now, also when saying goodbye fails
            s.quit()
    return message["Message-ID"]


def answers(address: str, password: str, since: date, ids: set[str], people: set[str], stranger=None) -> list[dict]:
    """What came into the inbox since that day in reply to one of `ids`, from one of `people`, or from a `stranger` with a job. Only reads, and marks nothing as read."""
    out = []
    try:
        with _imap(address, password) as box:
            box.select("INBOX", readonly=True)
            numbers = (box.search(None, "SINCE", since.strftime("%d-%b-%Y"))[1][0] or b"").split()
            for at in range(0, len(numbers), 200):
                for part in box.fetch(b",".join(numbers[at:at + 200]), f"(BODY.PEEK[HEADER.FIELDS ({_HEADERS})])")[1]:
                    if isinstance(part, tuple) and (m := classify(email.message_from_bytes(part[1], policy=default), ids, people, stranger)):
                        if m["kind"] in ("reply", "offer"):
                            found = box.fetch(part[0].split()[0], "(BODY.PEEK[]<0.200000>)")[1]
                            whole = email.message_from_bytes(next((p[1] for p in found if isinstance(p, tuple)), b""), policy=default)
                            m |= {"text": said(whole), "on": invited(whole)}
                        out.append(m)
    except (imaplib.IMAP4.error, OSError) as e:
        raise RuntimeError(f"Could not read Gmail: {type(e).__name__}") from None
    return out


def alerts(address: str, password: str, since: date) -> list[tuple[str, date, list[dict]]]:
    """What job sites sent since that day: (site, day, the jobs in that email). Only reads, and marks nothing as read."""
    out, senders = [], " OR ".join(sender for sender, _ in ALERTS.values())
    try:
        with _imap(address, password) as box:
            # The folder that also has what you archived. Its name depends on the language of the account.
            everything = next((m[0] for x in box.list()[1] if isinstance(x, bytes) and rb"\All" in x and (m := re.search(r'"[^"]*"$', x.decode()))), "INBOX")
            box.select(everything, readonly=True)
            numbers = (box.search(None, "X-GM-RAW", f'"from:({senders}) after:{since:%Y/%m/%d}"')[1][0] or b"").split()
            for at in range(0, len(numbers), 20):
                for part in box.fetch(b",".join(numbers[at:at + 20]), "(BODY.PEEK[]<0.400000>)")[1]:
                    if isinstance(part, tuple):
                        m = email.message_from_bytes(part[1], policy=default)
                        site = next((s for s, (sender, _) in ALERTS.items() if sender.rpartition("@")[2] in str(m["From"]).lower()), "")
                        if site:
                            out.append((site, _day(m).date(), jobs_in(_text(m.get_body(("html",))), ALERTS[site][1])))
    except (imaplib.IMAP4.error, OSError) as e:
        raise RuntimeError(f"Could not read Gmail: {type(e).__name__}") from None
    return out


def _job_page(href: str, link: str) -> str:
    """The job that a link in an alert leads to, without the end of the link: that says who you are. Empty when it leads elsewhere."""
    for _ in range(3):  # a link that counts clicks has the real one inside
        if m := re.search(rf"https?://[\w.-]*{link}", href, re.I):
            return m[0].replace("/comm/", "/")
        href = unquote(href)
    return ""


def jobs_in(page: str, link: str) -> list[dict]:
    """The jobs in an alert. Every site writes one the same way: a link, then the title, the company and the place, each in a box of its own."""
    cards, soup = [], BeautifulSoup(page, "html.parser")
    for x in soup(["style", "script", "title"]):
        x.decompose()
    for n in soup.descendants:
        if isinstance(n, Tag) and n.name == "a" and n.get("href"):
            url = _job_page(n["href"], link)
            if not cards or cards[-1][0] != url:  # the picture, the title and the button of a job all lead to it
                cards.append((url, []))
        elif type(n) is NavigableString and cards and n.strip():
            cards[-1][1].append(" ".join(n.split()))
    out = []
    for url, lines in cards:
        if url and len(lines) > 1:
            rest = [x.strip() for line in lines[1:7] for x in line.split(" · ")]
            rest = [x for x in rest if not re.fullmatch(r"[\W\d]*|.*\breviews?\)?", x, re.I)]  # no ratings
            years = next((x for x in rest if re.match(r"\d+\s*(?:\+|(?:-|–|to)\s*\d+)?\s*(?:yrs?|years?)\b", x, re.I)), "")
            pay = next((x for x in rest if re.search(r"[₹$€£]|\b(?:lacs?|lakhs?|lpa|inr|usd|eur)\b", x, re.I)), "")
            company, place, *_ = *(x for x in rest if x not in (years, pay)), "", ""
            out.append({"title": lines[0], "url": url, "company": company, "place": place, "years": years, "pay": pay})
    return out


def _day(m: EmailMessage) -> datetime:
    try:
        return parsedate_to_datetime(str(m.get("Date") or "")).astimezone().replace(tzinfo=None)
    except (TypeError, ValueError):
        return datetime.now()


def classify(m: EmailMessage, ids: set[str], people: set[str], stranger=None) -> dict | None:
    """What kind of message this is, from its headers alone. None when it has nothing to do with your applications.
    `stranger` tells from the sender and the subject whether somebody you do not follow yet writes about a job."""
    get = lambda name: str(m.get(name) or "")  # noqa: E731
    if get("Message-ID").strip() in ids:  # an email you sent to yourself
        return None
    refs = re.findall(r"<[^<>\s]+>", f"{get('In-Reply-To')} {get('References')}")
    sender = (re.findall(r"[^\s<>\"',;:()]+@[^\s<>\"',;:()]+", get("From")) or [""])[-1].lower()  # the last one: names can hold anything, like "Roe, Ann"
    failed = get("X-Failed-Recipients").lower()
    bounced = bool(failed) or sender.startswith(("mailer-daemon@", "postmaster@"))
    bulk = get("Precedence").lower() in ("bulk", "list")  # a newsletter is no answer
    # Google Calendar sends an invitation for the person who made it, and marks it as automatic.
    automatic = get("Auto-Submitted").lower() not in ("", "no") and "calendar" not in get("Sender").lower() or m.get("X-Autoreply") or get("Precedence").lower() == "auto_reply" or \
        re.match(r"(automatic reply|auto(matic)?[- ]?(reply|response)|out of (the )?office)", get("Subject"), re.I)
    known = ids & set(refs) or (failed if bounced else sender) in people and not bulk
    site = any(at.rpartition("@")[2] in sender for at, _ in ALERTS.values())
    if not known and (bounced or automatic or bulk or site or get("List-Id") or get("List-Unsubscribe") or not stranger or not stranger(sender, get("Subject"))):
        return None
    name = re.sub(r"<[^>]*>\s*$", "", get("From")).strip('" ')
    return {"id": get("Message-ID").strip(), "refs": refs, "from": failed or sender, "name": "" if "@" in name else " ".join(reversed(name.split(", "))), "subject": get("Subject"),
            "kind": "bounce" if bounced else "away" if automatic else "reply" if known else "offer", "at": _day(m).isoformat(timespec="seconds"), "text": ""}


def _text(part: EmailMessage | None) -> str:
    try:
        return part.get_content() if part else ""
    except (LookupError, UnicodeError):
        return ""


def invited(m: EmailMessage) -> str:
    """When the meeting in a calendar invitation starts, by the clock of this computer. Empty without one, or when it was called off."""
    event = next((_text(p) for p in m.walk() if p.get_content_type() == "text/calendar"), "")
    start = re.search(r"BEGIN:VEVENT.*?^DTSTART(?:;TZID=\"?([^:;\"\n]+)\"?)?(?:;[^:\n]*)?:(\d{8}T\d{6})(Z?)", re.sub(r"\r?\n[ \t]", "", event), re.S | re.M)
    if not start or not re.search(r"^METHOD:(REQUEST|PUBLISH)", event, re.M):
        return ""
    try:
        on = datetime.strptime(start[2], "%Y%m%dT%H%M%S")
        if start[1] or start[3]:
            with contextlib.suppress(KeyError, ValueError, OSError):  # a name that only Windows knows: they mostly write from your own country
                on = on.replace(tzinfo=timezone.utc if start[3] else ZoneInfo(start[1]))
        return on.astimezone().replace(tzinfo=None).isoformat(timespec="minutes")
    except (ValueError, OverflowError):  # there is no such day
        return ""


def said(m: EmailMessage) -> str:
    """The new words of a reply, without the email it quotes."""
    body = m.get_body(("plain", "html"))
    text = _text(body)
    if body and body.get_content_subtype() == "html":
        text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?i)<br[^>]*>|</p>|</div>", "\n", re.split(r'(?i)<div class="gmail_quote|<blockquote', text)[0])))
    text = re.split(r"(?m)^\s*(?:On\b(?:.|\n){5,250}?\bwrote:\s*$|-{2,}\s*Original Message|_{10,}|>)", text.replace("\r", ""))[0]
    return re.sub(r"\s*\n\s*\n\s*", "\n\n", text).strip()[:3000]
