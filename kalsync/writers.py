"""Zápis blokov do cieľových kalendárov, nezávisle od poskytovateľa.

  email_invite - pošle e-mailovú pozvánku (iTIP REQUEST/CANCEL) na adresu v cieľovom kalendári.
                 Spracuje ju každý kalendárový systém; zmena aj zrušenie sa prenesú.
  ics_file     - zapíše všetky aktuálne bloky do jedného .ics súboru (na import alebo odber).
"""
from __future__ import annotations

import logging
import smtplib
import ssl
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path

import icalendar

from .model import Block, Plan

log = logging.getLogger(__name__)


def _event(block: Block, title: str, color: str, label: str, organizer: str | None,
           attendee: str | None, cancelled: bool) -> icalendar.Event:
    ev = icalendar.Event()
    ev.add("UID", block.uid)
    ev.add("DTSTAMP", datetime.now(timezone.utc))
    ev.add("DTSTART", block.interval.start)
    ev.add("DTEND", block.interval.end)
    ev.add("SEQUENCE", block.sequence)
    ev.add("SUMMARY", title)
    ev.add("CLASS", "PRIVATE")
    ev.add("TRANSP", "OPAQUE")
    ev.add("CATEGORIES", [label])
    ev.add("COLOR", color)  # RFC 7986, podporuje časť klientov
    ev.add("X-MICROSOFT-CDO-BUSYSTATUS", "BUSY")
    ev.add("X-MICROSOFT-CDO-INTENDEDSTATUS", "BUSY")
    ev.add("STATUS", "CANCELLED" if cancelled else "CONFIRMED")
    if organizer:
        org = icalendar.vCalAddress(f"mailto:{organizer}")
        org.params["CN"] = icalendar.vText("kalsync")
        ev.add("ORGANIZER", org)
    if attendee:
        att = icalendar.vCalAddress(f"mailto:{attendee}")
        att.params["ROLE"] = icalendar.vText("REQ-PARTICIPANT")
        att.params["PARTSTAT"] = icalendar.vText("NEEDS-ACTION")
        att.params["RSVP"] = icalendar.vText("FALSE")
        ev.add("ATTENDEE", att)
    return ev


def build_itip(block: Block, method: str, title: str, color: str, label: str,
               organizer: str, attendee: str) -> bytes:
    cal = icalendar.Calendar()
    cal.add("PRODID", "-//kalsync//SK")
    cal.add("VERSION", "2.0")
    cal.add("METHOD", method)
    cal.add_component(_event(block, title, color, label, organizer, attendee, method == "CANCEL"))
    return cal.to_ical()


def build_message(block: Block, method: str, title: str, color: str, label: str,
                  sender: str, to: str) -> EmailMessage:
    ics = build_itip(block, method, title, color, label, sender, to)
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = ("Zrušené: " if method == "CANCEL" else "") + title
    msg["Date"] = format_datetime(datetime.now(timezone.utc))
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
    msg["X-Kalsync"] = "1"
    msg.set_content(
        "Automatický blok nedostupnosti (kalsync). Neobsahuje detaily iného klienta.\n"
        if method != "CANCEL" else "Blok nedostupnosti bol zrušený (kalsync).\n"
    )
    msg.add_alternative(ics, maintype="text", subtype="calendar", params={"method": method, "charset": "utf-8"})
    msg.add_attachment(ics, maintype="application", subtype="ics", filename="invite.ics")
    return msg


class EmailInviteWriter:
    def __init__(self, options: dict, smtp_cfg, dry_run_dir: Path | None = None):
        if smtp_cfg is None and dry_run_dir is None:
            raise ValueError("Zápis email_invite potrebuje sekciu [smtp].")
        self.to = options["to"]
        self.smtp_cfg = smtp_cfg
        self.dry_run_dir = dry_run_dir
        self._conn = None

    def _connection(self):
        if self._conn is None:
            c = self.smtp_cfg
            if c.security == "ssl":
                conn = smtplib.SMTP_SSL(c.host, c.port, context=ssl.create_default_context(), timeout=30)
            else:
                conn = smtplib.SMTP(c.host, c.port, timeout=30)
                if c.security == "starttls":
                    conn.starttls(context=ssl.create_default_context())
            if c.user:
                conn.login(c.user, c.password() or "")
            self._conn = conn
        return self._conn

    def _send(self, msg: EmailMessage) -> None:
        if self.dry_run_dir is not None:
            self.dry_run_dir.mkdir(parents=True, exist_ok=True)
            name = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}.eml"
            (self.dry_run_dir / name).write_bytes(bytes(msg))
            return
        self._connection().send_message(msg)

    def apply(self, plan: Plan, title: str, color: str, label: str) -> list[Block]:
        sender = self.smtp_cfg.sender if self.smtp_cfg else "kalsync@localhost"
        result = list(plan.keep)
        for b in plan.cancel:
            nb = type(b)(b.interval, b.uid, b.sequence + 1)
            try:
                self._send(build_message(nb, "CANCEL", title, color, label, sender, self.to))
                log.info("%s: zrušený blok %s", plan.target, b.interval.key)
            except Exception as exc:  # noqa: BLE001
                log.error("%s: zrušenie %s zlyhalo, skúsim nabudúce: %s", plan.target, b.interval.key, exc)
                result.append(b)
        for b in plan.create:
            try:
                self._send(build_message(b, "REQUEST", title, color, label, sender, self.to))
                log.info("%s: nový blok %s", plan.target, b.interval.key)
                result.append(b)
            except Exception as exc:  # noqa: BLE001
                log.error("%s: odoslanie %s zlyhalo, skúsim nabudúce: %s", plan.target, b.interval.key, exc)
        return result

    def close(self):
        if self._conn is not None:
            try:
                self._conn.quit()
            except Exception:  # noqa: BLE001
                pass


class IcsFileWriter:
    def __init__(self, options: dict, smtp_cfg=None, dry_run_dir=None):
        self.dir = Path(options["dir"])
        self.name = options.get("name")

    def apply(self, plan: Plan, title: str, color: str, label: str) -> list[Block]:
        blocks = sorted(plan.keep + plan.create, key=lambda b: b.interval)
        cal = icalendar.Calendar()
        cal.add("PRODID", "-//kalsync//SK")
        cal.add("VERSION", "2.0")
        cal.add("METHOD", "PUBLISH")
        cal.add("X-WR-CALNAME", f"kalsync {label}")
        for b in blocks:
            cal.add_component(_event(b, title, color, label, None, None, False))
        self.dir.mkdir(parents=True, exist_ok=True)
        out = self.dir / (self.name or f"bloky-pre-{plan.target}.ics")
        out.write_bytes(cal.to_ical())
        log.info("%s: %d blokov zapísaných do %s", plan.target, len(blocks), out)
        return blocks

    def close(self):
        pass


WRITERS = {"email_invite": EmailInviteWriter, "ics_file": IcsFileWriter}


def make_writer(cfg, smtp_cfg, dry_run_dir):
    cls = WRITERS.get(cfg.type)
    if cls is None:
        raise ValueError(f"Neznámy typ zápisu '{cfg.type}'. Možnosti: {', '.join(WRITERS)}")
    return cls(cfg.options, smtp_cfg, dry_run_dir)
