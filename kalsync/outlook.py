"""Voliteľný čitateľ pre klasický Outlook na Windows (bez API servera, ovláda len lokálnu aplikáciu).

Použije vstavanú funkciu Outlooku „Uložiť kalendár“ (CalendarSharing.SaveAsICal) v režime
„iba dostupnosť“: do dočasného súboru sa zapíšu len časy obsadenosti, bez názvov a účastníkov.
Nový Outlook pre Windows túto automatizáciu nepodporuje; tam použi ics_file, ics_url alebo mail_dir.
"""
from __future__ import annotations

import logging
import os
import sys
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

OL_FOLDER_CALENDAR = 9
OL_FREE_BUSY_ONLY = 0  # OlCalendarDetail.olFreeBusyOnly


def _dispatch():
    if sys.platform != "win32":
        raise RuntimeError("Čítanie outlook_com funguje len na Windows s klasickým Outlookom.")
    try:
        import win32com.client  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Chýba balík pywin32 (pip install pywin32).") from exc
    return win32com.client.Dispatch("Outlook.Application")


def _calendar_folder(app, account: str | None):
    ns = app.GetNamespace("MAPI")
    if not account:
        return ns.GetDefaultFolder(OL_FOLDER_CALENDAR)
    want = account.strip().lower()
    names = []
    for i in range(1, ns.Stores.Count + 1):
        store = ns.Stores.Item(i)
        names.append(store.DisplayName)
        if store.DisplayName.strip().lower() == want:
            return store.GetDefaultFolder(OL_FOLDER_CALENDAR)
    raise RuntimeError(f"Účet '{account}' sa v Outlooku nenašiel. Dostupné: {', '.join(names)}")


def export_free_busy(account: str | None, start, end, app=None) -> bytes:
    """Vráti .ics s obsadenosťou daného účtu medzi start a end (lokálny čas Outlooku)."""
    app = app or _dispatch()
    folder = _calendar_folder(app, account)
    exporter = folder.GetCalendarExporter()
    exporter.CalendarDetail = OL_FREE_BUSY_ONLY
    exporter.IncludeWholeCalendar = False
    exporter.IncludeAttachments = False
    exporter.IncludePrivateDetails = False
    exporter.RestrictToWorkingHours = False
    exporter.StartDate = start
    exporter.EndDate = end
    fd, tmp = tempfile.mkstemp(suffix=".ics", prefix="kalsync-")
    os.close(fd)
    try:
        exporter.SaveAsICal(tmp)
        return Path(tmp).read_bytes()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def read_outlook_com(options: dict, opts, app=None):
    from .readers import _parse_ics_bytes, intervals_from_calendar

    start = opts.window_start.astimezone(opts.local_tz).replace(tzinfo=None)
    end = opts.window_end.astimezone(opts.local_tz).replace(tzinfo=None)
    data = export_free_busy(options.get("account"), start, end, app=app)
    out = []
    for cal in _parse_ics_bytes(data, "Outlook"):
        out += intervals_from_calendar(cal, opts)
    return out
