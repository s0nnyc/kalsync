"""Rozdiely medzi Windows a Linuxom: zámok proti súbežným behom a upozornenie na ploche."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


class RunLock:
    """Zabráni dvom behom naraz (napr. keď Plánovač spustí ďalší beh, kým predošlý pracuje)."""

    def __init__(self, path: Path):
        self.path = path
        self._f = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.path, "a+")
        try:
            if sys.platform == "win32":
                import msvcrt

                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self._f.close()
            self._f = None
            return False

    def release(self) -> None:
        if self._f is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        self._f.close()
        self._f = None


_PS_TOAST = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$t = [Security.SecurityElement]::Escape($env:KALSYNC_TITLE)
$b = [Security.SecurityElement]::Escape($env:KALSYNC_BODY)
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>")
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def notify(title: str, body: str) -> None:
    """Upozornenie na ploche. Nikdy nezhodí beh, keď sa nepodarí."""
    try:
        if sys.platform == "win32":
            import os

            import base64

            env = dict(os.environ, KALSYNC_TITLE=title, KALSYNC_BODY=body)
            encoded = base64.b64encode(_PS_TOAST.encode("utf-16-le")).decode()
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                 "-EncodedCommand", encoded],
                env=env, check=False, timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        elif sys.platform == "darwin":
            subprocess.run(["osascript", "-e", f"display notification {body!r} with title {title!r}"], check=False)
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", "-a", "kalsync", title, body], check=False)
    except Exception:  # noqa: BLE001
        pass
