from __future__ import annotations

import email
import textwrap
from datetime import datetime, timedelta, timezone
from email import policy
from pathlib import Path

import icalendar

from kalsync.cli import find_conflicts, main
from kalsync.core import merge, plan_for_target
from kalsync.model import Block, Interval
from kalsync.readers import ReadOptions, intervals_from_calendar, read_mail_dir
from kalsync.state import State
from kalsync.writers import build_itip

UTC = timezone.utc


def day(n: int, h: int, m: int = 0) -> datetime:
    base = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return base + timedelta(days=n, hours=h, minutes=m)


def z(dt: datetime) -> str:
    return dt.strftime("%Y%m%dT%H%M%SZ")


def vevent(uid, start, end, summary="Busy", extra=""):
    return f"BEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:{z(datetime.now(UTC))}\r\nDTSTART:{z(start)}\r\nDTEND:{z(end)}\r\nSUMMARY:{summary}\r\n{extra}END:VEVENT\r\n"


def vcal(*events, method=""):
    m = f"METHOD:{method}\r\n" if method else ""
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:test\r\n" + m + "".join(events) + "END:VCALENDAR\r\n").encode()


def opts():
    return ReadOptions(day(0, 0), day(14, 0), local_tz=UTC)


def test_statuses_and_recurrence():
    cal = icalendar.Calendar.from_ical(vcal(
        vevent("1", day(1, 9), day(1, 10), "Busy"),
        vevent("2", day(1, 11), day(1, 12), "Free"),
        vevent("3", day(1, 13), day(1, 14), "Tentative"),
        vevent("4", day(1, 15), day(1, 16), "Projekt X", "TRANSP:TRANSPARENT\r\n"),
        vevent("5", day(2, 8), day(2, 9), "Standup", "RRULE:FREQ=DAILY;COUNT=3\r\n"),
        vevent("6", day(1, 17), day(1, 18), "Zrušené", "STATUS:CANCELLED\r\n"),
        vevent("x@kalsync", day(1, 19), day(1, 20), "[B] Obsadené"),
    ))
    ivs = intervals_from_calendar(cal, opts())
    starts = sorted(iv.start for iv in ivs)
    assert day(1, 9) in starts and day(1, 13) in starts
    assert day(1, 11) not in starts and day(1, 15) not in starts and day(1, 17) not in starts
    assert day(1, 19) not in starts  # vlastný blok sa nekopíruje späť
    assert sum(1 for s in starts if s.hour == 8) == 3


def test_merge_and_plan():
    m = merge([Interval(day(1, 9), day(1, 10)), Interval(day(1, 9, 30), day(1, 11)), Interval(day(1, 13), day(1, 14))])
    assert m == [Interval(day(1, 9), day(1, 11)), Interval(day(1, 13), day(1, 14))]
    old = Block(Interval(day(1, 13), day(1, 14)), "a@kalsync")
    gone = Block(Interval(day(2, 13), day(2, 14)), "b@kalsync")
    past = Block(Interval(day(-1, 9), day(-1, 10)), "c@kalsync")
    plan = plan_for_target("A", m, [old, gone, past], day(0, 0))
    assert [b.interval for b in plan.create] == [Interval(day(1, 9), day(1, 11))]
    assert plan.cancel == [gone]
    assert plan.keep == [old]


def test_conflicts():
    c = find_conflicts({"A": [Interval(day(1, 9), day(1, 10))], "B": [Interval(day(1, 9, 30), day(1, 11))]})
    assert c == [("A", "B", Interval(day(1, 9, 30), day(1, 10)))]


def _mail(path: Path, method: str, uid: str, start, end, seq=0, sender="kolega@firma.sk"):
    ics = vcal(vevent(uid, start, end, "Porada", f"SEQUENCE:{seq}\r\n"), method=method)
    msg = email.message.EmailMessage(policy=policy.default)
    msg["From"] = sender
    msg["To"] = "ja@firma.sk"
    msg["Subject"] = "pozvánka"
    msg.set_content("x")
    msg.add_alternative(ics, maintype="text", subtype="calendar", params={"method": method})
    path.write_bytes(bytes(msg))


def test_mail_dir(tmp_path):
    _mail(tmp_path / "1.eml", "REQUEST", "m1", day(1, 9), day(1, 10))
    _mail(tmp_path / "2.eml", "REQUEST", "m1", day(1, 14), day(1, 15), seq=1)  # presun
    _mail(tmp_path / "3.eml", "REQUEST", "m2", day(2, 9), day(2, 10))
    _mail(tmp_path / "4.eml", "CANCEL", "m2", day(2, 9), day(2, 10), seq=1)  # zrušenie
    _mail(tmp_path / "5.eml", "REQUEST", "m3", day(3, 9), day(3, 10), sender="bloky@moje.sk")
    o = opts()
    o.ignore_senders = {"bloky@moje.sk"}
    ivs = read_mail_dir({"dir": str(tmp_path)}, o)
    assert ivs == [Interval(day(1, 14), day(1, 15))]


def test_itip_shape():
    b = Block(Interval(day(1, 9), day(1, 10)), "u@kalsync", 2)
    cal = icalendar.Calendar.from_ical(build_itip(b, "CANCEL", "[A] Obsadené", "#123456", "A", "s@x.sk", "t@y.sk"))
    ev = next(iter(cal.walk("VEVENT")))
    assert str(cal["METHOD"]) == "CANCEL"
    assert str(ev["STATUS"]) == "CANCELLED" and int(ev["SEQUENCE"]) == 2
    assert str(ev["X-MICROSOFT-CDO-BUSYSTATUS"]) == "BUSY"
    assert "Porada" not in cal.to_ical().decode()


def _config(tmp: Path, writer_a: str, writer_b: str) -> Path:
    cfg = tmp / "config.toml"
    cfg.write_text(textwrap.dedent(f"""
        [general]
        days_ahead = 14
        state_file = "state.json"

        [smtp]
        host = "localhost"
        sender = "bloky@moje.sk"

        [[source]]
        id = "A"
        color = "#E07A5F"
        read = [{{ type = "ics_file", path = "in/a*.ics" }}]
        write = {writer_a}

        [[source]]
        id = "B"
        color = "#3D85C6"
        read = [{{ type = "ics_file", path = "in/b*.ics" }}]
        write = {writer_b}
    """), encoding="utf-8")
    return cfg


def test_end_to_end(tmp_path):
    (tmp_path / "in").mkdir()
    a = tmp_path / "in/a.ics"
    b = tmp_path / "in/b.ics"
    a.write_bytes(vcal(vevent("a1", day(1, 9), day(1, 10), "Tajný projekt A")))
    b.write_bytes(vcal(vevent("b1", day(1, 9, 30), day(1, 11), "Tajný projekt B"),
                       vevent("b2", day(2, 13), day(2, 14), "Iné")))
    cfg = _config(tmp_path, '{ type = "ics_file", dir = "out" }', '{ type = "email_invite", to = "ja@firma-b.sk" }')

    # suchý beh: nič sa neposiela ani neuloží do stavu
    assert main(["-c", str(cfg), "run", "--dry-run", str(tmp_path / "dry")]) == 0
    emls = list((tmp_path / "dry/B").glob("*.eml"))
    assert len(emls) == 1
    assert "Tajný" not in emls[0].read_text(errors="ignore")
    assert not (tmp_path / "state.json").exists()

    # ostrý beh so zápisom do súboru pre A a „odoslaním“ pre B (SMTP podvrhnuté)
    sent = []
    import kalsync.writers as w
    w.EmailInviteWriter._send = lambda self, msg: sent.append(msg)
    assert main(["-c", str(cfg), "run"]) == 0
    out_a = (tmp_path / "out/bloky-pre-A.ics").read_text()
    assert out_a.count("BEGIN:VEVENT") == 2 and "Tajný" not in out_a
    assert len(sent) == 1 and sent[0]["Subject"] == "[A] Obsadené"
    st = State(tmp_path / "state.json")
    assert len(st.get("A")) == 2 and len(st.get("B")) == 1

    # A teraz v exporte vidí aj náš blok (ako „Busy“, s cudzím UID) -> nesmie sa vrátiť do B
    blocks_a = st.get("A")
    a.write_bytes(vcal(vevent("a1", day(1, 9), day(1, 11), "Tajný projekt A"),  # presunuté/predĺžené
                       *[vevent(f"echo{i}", bl.interval.start, bl.interval.end, "Busy") for i, bl in enumerate(blocks_a)]))
    sent.clear()
    assert main(["-c", str(cfg), "run"]) == 0
    subjects = sorted(m["Subject"] for m in sent)
    assert subjects == ["Zrušené: [A] Obsadené", "[A] Obsadené"]
    st = State(tmp_path / "state.json")
    assert [bl.interval for bl in st.get("B")] == [Interval(day(1, 9), day(1, 11))]


class _FakeExporter:
    def __init__(self, data: bytes):
        self.data = data

    def SaveAsICal(self, path):
        assert self.CalendarDetail == 0 and self.IncludePrivateDetails is False
        Path(path).write_bytes(self.data)


class _FakeFolder:
    def __init__(self, data):
        self.data = data

    def GetCalendarExporter(self):
        return _FakeExporter(self.data)


class _FakeStores:
    def __init__(self, stores):
        self._s = stores
        self.Count = len(stores)

    def Item(self, i):
        return self._s[i - 1]


class _FakeStore:
    def __init__(self, name, data):
        self.DisplayName = name
        self._d = data

    def GetDefaultFolder(self, n):
        assert n == 9
        return _FakeFolder(self._d)


class _FakeApp:
    def __init__(self, stores):
        self.ns = type("NS", (), {"Stores": _FakeStores(stores), "GetDefaultFolder": lambda s, n: _FakeFolder(stores[0]._d)})()

    def GetNamespace(self, name):
        return self.ns


def test_outlook_com_reader_with_fake_outlook():
    from kalsync.outlook import read_outlook_com

    data_a = vcal(vevent("o1", day(1, 9), day(1, 10), "Busy"), vevent("o2", day(1, 12), day(1, 13), "Free"))
    data_b = vcal(vevent("o3", day(2, 9), day(2, 10), "Busy"))
    app = _FakeApp([_FakeStore("ja@klient-a.sk", data_a), _FakeStore("ja@klient-b.sk", data_b)])
    assert read_outlook_com({"account": "JA@klient-b.sk"}, opts(), app=app) == [Interval(day(2, 9), day(2, 10))]
    assert read_outlook_com({}, opts(), app=app) == [Interval(day(1, 9), day(1, 10))]
    import pytest
    with pytest.raises(RuntimeError, match="nenašiel"):
        read_outlook_com({"account": "iny"}, opts(), app=app)


def test_run_lock(tmp_path):
    from kalsync.platform import RunLock

    a, b = RunLock(tmp_path / "x.lock"), RunLock(tmp_path / "x.lock")
    assert a.acquire()
    assert not b.acquire()
    a.release()
    assert b.acquire()
    b.release()


def test_keyring_password(tmp_path, monkeypatch):
    import keyring

    store = {}
    monkeypatch.setattr(keyring, "get_password", lambda s, u: store.get((s, u)))
    cfg = _config(tmp_path, '{ type = "ics_file", dir = "out" }', '{ type = "ics_file", dir = "out" }')
    cfg.write_text(cfg.read_text().replace('sender = "bloky@moje.sk"', 'sender = "bloky@moje.sk"\npassword_keyring = "kalsync"'))
    from kalsync.config import load

    smtp = load(cfg).smtp
    import pytest
    with pytest.raises(RuntimeError, match="set-password"):
        smtp.password()
    store[("kalsync", "bloky@moje.sk")] = "tajne"
    assert smtp.password() == "tajne"
