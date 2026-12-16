from __future__ import annotations

import os
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib


@dataclass
class ReaderCfg:
    type: str
    options: dict


@dataclass
class WriterCfg:
    type: str
    options: dict


@dataclass
class SourceCfg:
    id: str
    label: str
    color: str
    readers: list[ReaderCfg]
    writer: WriterCfg | None


@dataclass
class SmtpCfg:
    host: str
    port: int
    security: str  # "starttls" | "ssl" | "none"
    user: str | None
    password_command: str | None
    password_env: str | None
    sender: str
    password_keyring: str | None = None

    def password(self) -> str | None:
        if self.password_env and os.environ.get(self.password_env):
            return os.environ[self.password_env]
        if self.password_keyring:
            import keyring  # Windows: Správca poverení, Linux: kľúčenka

            pw = keyring.get_password(self.password_keyring, self.user or self.sender)
            if pw is None:
                raise RuntimeError(
                    f"Heslo pre {self.user or self.sender} nie je uložené. Spusti: kalsync set-password"
                )
            return pw
        if self.password_command:
            out = subprocess.run(shlex.split(self.password_command), capture_output=True, text=True, check=True)
            return out.stdout.strip()
        return None


@dataclass
class Config:
    days_ahead: int
    include_tentative: bool
    include_all_day: bool
    min_minutes: int
    block_title: str
    state_file: Path
    log_file: Path | None
    smtp: SmtpCfg | None
    sources: list[SourceCfg] = field(default_factory=list)


def default_config_path() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "kalsync" / "config.toml"
    return Path.home() / ".config" / "kalsync" / "config.toml"


def _expand(p: str | None, base: Path) -> Path | None:
    if not p:
        return None
    path = Path(os.path.expanduser(os.path.expandvars(p)))
    return path if path.is_absolute() else (base / path)


def load(path: str | Path) -> Config:
    path = Path(path).expanduser().resolve()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    base = path.parent
    g = data.get("general", {})
    smtp = None
    if "smtp" in data:
        s = data["smtp"]
        smtp = SmtpCfg(
            host=s["host"],
            port=int(s.get("port", 587)),
            security=s.get("security", "starttls"),
            user=s.get("user"),
            password_command=s.get("password_command"),
            password_env=s.get("password_env"),
            sender=s["sender"],
            password_keyring=s.get("password_keyring"),
        )
    sources = []
    ids = set()
    for src in data.get("source", []):
        sid = src["id"]
        if sid in ids:
            raise ValueError(f"Zdroj '{sid}' je v konfigurácii dvakrát.")
        ids.add(sid)
        readers = []
        for r in src.get("read", []):
            opts = {k: v for k, v in r.items() if k != "type"}
            for k in ("path", "dir"):
                if k in opts:
                    opts[k] = str(_expand(opts[k], base))
            readers.append(ReaderCfg(r["type"], opts))
        writer = None
        if "write" in src:
            w = dict(src["write"])
            wtype = w.pop("type")
            if "dir" in w:
                w["dir"] = str(_expand(w["dir"], base))
            writer = WriterCfg(wtype, w)
        sources.append(
            SourceCfg(
                id=sid,
                label=src.get("label", sid),
                color=src.get("color", "#9E9E9E"),
                readers=readers,
                writer=writer,
            )
        )
    if len(sources) < 2:
        raise ValueError("Treba aspoň dva zdroje ([[source]]).")
    return Config(
        days_ahead=int(g.get("days_ahead", 14)),
        include_tentative=bool(g.get("include_tentative", True)),
        include_all_day=bool(g.get("include_all_day", True)),
        min_minutes=int(g.get("min_minutes", 5)),
        block_title=g.get("block_title", "[{label}] Obsadené"),
        state_file=_expand(g.get("state_file", "state.json"), base),
        log_file=_expand(g.get("log_file"), base),
        smtp=smtp,
        sources=sources,
    )
