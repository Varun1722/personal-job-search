"""Sends from your own Gmail and notices answers.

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
from datetime import date, datetime
from email.message import EmailMessage
from email.policy import default
from email.utils import formataddr, formatdate, make_msgid, parsedate_to_datetime
from pathlib import Path

REFUSED = "Gmail did not accept that. Use an app password (16 letters), not your normal password, and check the address."
_HEADERS = "FROM DATE SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES AUTO-SUBMITTED X-AUTOREPLY PRECEDENCE X-FAILED-RECIPIENTS"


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


def answers(address: str, password: str, since: date, ids: set[str], people: set[str]) -> list[dict]:
    """What came into the inbox since that day in reply to one of `ids`, or from one of `people`. Only reads, and marks nothing as read."""
    out = []
    try:
        with _imap(address, password) as box:
            box.select("INBOX", readonly=True)
            numbers = (box.search(None, "SINCE", since.strftime("%d-%b-%Y"))[1][0] or b"").split()
            for at in range(0, len(numbers), 200):
                for part in box.fetch(b",".join(numbers[at:at + 200]), f"(BODY.PEEK[HEADER.FIELDS ({_HEADERS})])")[1]:
                    if isinstance(part, tuple) and (m := classify(email.message_from_bytes(part[1], policy=default), ids, people)):
                        if m["kind"] == "reply":
                            found = box.fetch(part[0].split()[0], "(BODY.PEEK[]<0.200000>)")[1]
                            raw = next((p[1] for p in found if isinstance(p, tuple)), b"")
                            m["text"] = said(email.message_from_bytes(raw, policy=default))
                        out.append(m)
    except (imaplib.IMAP4.error, OSError) as e:
        raise RuntimeError(f"Could not read Gmail: {type(e).__name__}") from None
    return out


def classify(m: EmailMessage, ids: set[str], people: set[str]) -> dict | None:
    """What kind of message this is, from its headers alone. None when it has nothing to do with your applications."""
    get = lambda name: str(m.get(name) or "")  # noqa: E731
    if get("Message-ID").strip() in ids:  # an email you sent to yourself
        return None
    refs = re.findall(r"<[^<>\s]+>", f"{get('In-Reply-To')} {get('References')}")
    sender = (re.findall(r"[^\s<>\"',;:()]+@[^\s<>\"',;:()]+", get("From")) or [""])[-1].lower()  # the last one: names can hold anything, like "Roe, Ann"
    failed = get("X-Failed-Recipients").lower()
    bounced = bool(failed) or sender.startswith(("mailer-daemon@", "postmaster@"))
    if not ids & set(refs) and ((failed if bounced else sender) not in people or get("Precedence").lower() in ("bulk", "list")):  # a newsletter is no answer
        return None
    automatic = get("Auto-Submitted").lower() not in ("", "no") or m.get("X-Autoreply") or get("Precedence").lower() == "auto_reply" or \
        re.match(r"(automatic reply|auto(matic)?[- ]?(reply|response)|out of (the )?office)", get("Subject"), re.I)
    try:
        at = parsedate_to_datetime(get("Date")).astimezone().replace(tzinfo=None)
    except (TypeError, ValueError):
        at = datetime.now()
    return {"id": get("Message-ID").strip(), "refs": refs, "from": failed or sender, "kind": "bounce" if bounced else "away" if automatic else "reply",
            "at": at.isoformat(timespec="seconds"), "text": ""}


def said(m: EmailMessage) -> str:
    """The new words of a reply, without the email it quotes."""
    body = m.get_body(("plain", "html"))
    if not body:
        return ""
    try:
        text = body.get_content()
    except (LookupError, UnicodeError, KeyError):
        return ""
    if body.get_content_subtype() == "html":
        text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?i)<br[^>]*>|</p>|</div>", "\n", re.split(r'(?i)<div class="gmail_quote|<blockquote', text)[0])))
    text = re.split(r"(?m)^\s*(?:On\b(?:.|\n){5,250}?\bwrote:\s*$|-{2,}\s*Original Message|_{10,}|>)", text.replace("\r", ""))[0]
    return re.sub(r"\s*\n\s*\n\s*", "\n\n", text).strip()[:3000]
