"""Čítanie obsadenosti zo zdrojov. Každý čitateľ vráti zoznam Interval bez detailov.

Typy čitateľov (nezávislé od poskytovateľa):
  ics_url   - zverejnený odkaz na kalendár (.ics), ideálne v režime „iba dostupnosť“
  ics_file  - súbor(y) .ics v priečinku (export z ľubovoľného klienta)
  mail_dir  - priečinok so stiahnutou poštou (.eml alebo Maildir); číta pozvánky text/calendar
  outlook_com - (Windows) klasický Outlook na notebooku, export „iba dostupnosť“ bez súborov
"""
from __future__ import annotations

import email
import glob
import logging
import os
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from email import policy
from pathlib import Path

import icalendar
import recurring_ical_events

from .model import Interval

log = logging.getLogger(__name__)

FREE_WORDS = {"free", "voľno", "volno", "frei", "libre"}
TENTATIVE_WORDS = {"tentative", "predbežne", "predbezne", "vorläufig"}


class ReadOptions:
    def __init__(self, window_start: datetime, window_end: datetime, include_tentative=True,
                 include_all_day=True, local_tz=None, ignore_uid_suffix="@kalsync",
                 ignore_senders=()):
        self.window_start = window_start
        self.window_end = window_end
        self.include_tentative = include_tentative
        self.include_all_day = include_all_day
        self.local_tz = local_tz or datetime.now().astimezone().tzinfo
        self.ignore_uid_suffix = ignore_uid_suffix
        self.ignore_senders = {s.lower() for s in ignore_senders}


def _to_utc(value, local_tz) -> tuple[datetime, bool]:
    """Vráti (UTC datetime, je_celodenný)."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=local_tz)
        return value.astimezone(timezone.utc), False
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=local_tz).astimezone(timezone.utc), True
    raise TypeError(f"Neznámy typ dátumu: {type(value)}")


def _status_of(ev) -> str:
    """busy | tentative | free | cancelled"""
    if str(ev.get("STATUS", "")).upper() == "CANCELLED":
        return "cancelled"
    ms = str(ev.get("X-MICROSOFT-CDO-BUSYSTATUS", "")).upper()
    if ms == "FREE":
        return "free"
    if ms == "TENTATIVE":
        return "tentative"
    if ms in ("BUSY", "OOF", "WORKINGELSEWHERE"):
        return "busy"
    if str(ev.get("TRANSP", "OPAQUE")).upper() == "TRANSPARENT":
        return "free"
    # Exporty „iba dostupnosť“ často dávajú stav do názvu (Busy/Free/Tentative).
    summary = str(ev.get("SUMMARY", "")).strip().lower()
    if summary in FREE_WORDS:
        return "free"
    if summary in TENTATIVE_WORDS or str(ev.get("STATUS", "")).upper() == "TENTATIVE":
        return "tentative"
    return "busy"


def intervals_from_calendar(cal: icalendar.Calendar, opts: ReadOptions) -> list[Interval]:
    out: list[Interval] = []
    # rozšíri opakované udalosti do okna; detaily sa ďalej nepoužívajú
    events = recurring_ical_events.of(cal).between(
        opts.window_start - timedelta(days=1), opts.window_end + timedelta(days=1)
    )
    for ev in events:
        uid = str(ev.get("UID", ""))
        if opts.ignore_uid_suffix and uid.endswith(opts.ignore_uid_suffix):
            continue  # vlastné bloky kalsync sa nikdy nekopírujú späť
        st = _status_of(ev)
        if st in ("free", "cancelled"):
            continue
        if st == "tentative" and not opts.include_tentative:
            continue
        if "DTSTART" not in ev:
            continue
        start, all_day = _to_utc(ev["DTSTART"].dt, opts.local_tz)
        if "DTEND" in ev:
            end, _ = _to_utc(ev["DTEND"].dt, opts.local_tz)
        elif "DURATION" in ev:
            end = start + ev["DURATION"].dt
        else:
            end = start + (timedelta(days=1) if all_day else timedelta(0))
        if all_day and not opts.include_all_day:
            continue
        start = max(start, opts.window_start)
        end = min(end, opts.window_end)
        if end <= start:
            continue
        out.append(Interval(start, end))
    return out


def _parse_ics_bytes(data: bytes, where: str) -> list[icalendar.Calendar]:
    try:
        return list(icalendar.Calendar.from_ical(data, multiple=True))
    except Exception as exc:  # noqa: BLE001
        log.warning("Súbor %s sa nedá prečítať ako iCalendar: %s", where, exc)
        return []


def read_ics_url(options: dict, opts: ReadOptions) -> list[Interval]:
    url = options["url"]
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    req = urllib.request.Request(url, headers={"User-Agent": "kalsync/0.1"})
    with urllib.request.urlopen(req, timeout=int(options.get("timeout", 30))) as resp:
        data = resp.read()
    out = []
    for cal in _parse_ics_bytes(data, "URL"):
        out += intervals_from_calendar(cal, opts)
    return out


def read_ics_file(options: dict, opts: ReadOptions) -> list[Interval]:
    pattern = options["path"]
    files = sorted(glob.glob(pattern), key=os.path.getmtime)
    if not files:
        log.warning("Pre vzor %s sa nenašiel žiadny súbor .ics.", pattern)
        return []
    if options.get("newest_only", True):
        files = files[-1:]
    max_age_h = options.get("max_age_hours")
    out = []
    for f in files:
        if max_age_h is not None:
            age_h = (datetime.now().timestamp() - os.path.getmtime(f)) / 3600
            if age_h > float(max_age_h):
                log.warning("Súbor %s je starší ako %s h, preskakujem ho.", f, max_age_h)
                continue
        for cal in _parse_ics_bytes(Path(f).read_bytes(), f):
            out += intervals_from_calendar(cal, opts)
    return out


def _iter_mail_files(directory: str):
    d = Path(directory)
    if (d / "cur").is_dir() or (d / "new").is_dir():  # Maildir
        for sub in ("cur", "new"):
            if (d / sub).is_dir():
                yield from (p for p in (d / sub).iterdir() if p.is_file())
    else:
        yield from (p for p in d.rglob("*.eml") if p.is_file())


def read_mail_dir(options: dict, opts: ReadOptions) -> list[Interval]:
    """Zostaví kalendár z pozvánok v pošte: REQUEST pridá/aktualizuje, CANCEL odstráni.

    Pozor: nezachytí stretnutia, ktoré nemajú pozvánku (napr. založené ručne bez účastníkov).
    """
    events: dict[str, tuple[int, datetime, icalendar.Event]] = {}
    cancelled: dict[str, int] = {}
    for path in _iter_mail_files(options["dir"]):
        try:
            msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
        except Exception as exc:  # noqa: BLE001
            log.warning("E-mail %s sa nedá prečítať: %s", path, exc)
            continue
        sender = email.utils.parseaddr(str(msg.get("From", "")))[1].lower()
        if sender and sender in opts.ignore_senders:
            continue
        for part in msg.walk():
            ctype = part.get_content_type()
            fname = (part.get_filename() or "").lower()
            if ctype not in ("text/calendar", "application/ics") and not fname.endswith(".ics"):
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            for cal in _parse_ics_bytes(payload, str(path)):
                method = str(cal.get("METHOD", "REQUEST")).upper()
                for ev in cal.walk("VEVENT"):
                    uid = str(ev.get("UID", ""))
                    if not uid or uid.endswith(opts.ignore_uid_suffix):
                        continue
                    seq = int(ev.get("SEQUENCE", 0))
                    rid = ev.get("RECURRENCE-ID")
                    key = uid + ("|" + rid.to_ical().decode() if rid else "")
                    stamp = ev.get("DTSTAMP").dt if ev.get("DTSTAMP") else datetime.min.replace(tzinfo=timezone.utc)
                    if method == "CANCEL":
                        cancelled[key] = max(cancelled.get(key, -1), seq)
                        continue
                    if method not in ("REQUEST", "PUBLISH"):
                        continue
                    prev = events.get(key)
                    if prev is None or (seq, stamp) >= (prev[0], prev[1]):
                        events[key] = (seq, stamp, ev)
    cal = icalendar.Calendar()
    for key, (seq, _stamp, ev) in events.items():
        if key in cancelled and cancelled[key] >= seq:
            continue
        cal.add_component(ev)
    return intervals_from_calendar(cal, opts)


def _read_outlook_com(options: dict, opts: ReadOptions) -> list[Interval]:
    from .outlook import read_outlook_com

    return read_outlook_com(options, opts)


READERS = {
    "ics_url": read_ics_url,
    "ics_file": read_ics_file,
    "mail_dir": read_mail_dir,
    "outlook_com": _read_outlook_com,
}


def read_source(readers, opts: ReadOptions) -> list[Interval]:
    out: list[Interval] = []
    for r in readers:
        fn = READERS.get(r.type)
        if fn is None:
            raise ValueError(f"Neznámy typ čítania '{r.type}'. Možnosti: {', '.join(READERS)}")
        out += fn(r.options, opts)
    return out
