from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from . import __version__
from .config import default_config_path, load
from .core import drop_own_echoes, merge, plan_for_target
from .model import Interval
from .platform import RunLock, notify
from .readers import ReadOptions, read_source
from .state import State
from .writers import make_writer

log = logging.getLogger("kalsync")


def _setup_logging(log_file: Path | None, verbose: bool) -> None:
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # pythonw.exe (Plánovač úloh) nemá konzolu
        handlers.append(logging.StreamHandler(sys.stderr))
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)


def _window(days: int) -> tuple[datetime, datetime]:
    local = datetime.now().astimezone()
    start = datetime.combine(local.date(), time.min, tzinfo=local.tzinfo).astimezone(timezone.utc)
    return start, start + timedelta(days=days)


def find_conflicts(busy: dict[str, list[Interval]]) -> list[tuple[str, str, Interval]]:
    ids = list(busy)
    out = []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            for x in busy[a]:
                for y in busy[b]:
                    s, e = max(x.start, y.start), min(x.end, y.end)
                    if s < e:
                        out.append((a, b, Interval(s, e)))
    return sorted(out, key=lambda t: t[2])


DNI = ["po", "ut", "st", "št", "pi", "so", "ne"]


def _fmt(iv: Interval) -> str:
    s, e = iv.start.astimezone(), iv.end.astimezone()
    if s.date() == e.date():
        return f"{DNI[s.weekday()]} {s:%d.%m. %H:%M}–{e:%H:%M}"
    return f"{DNI[s.weekday()]} {s:%d.%m. %H:%M} – {DNI[e.weekday()]} {e:%d.%m. %H:%M}"


def cmd_run(args) -> int:
    cfg = load(args.config)
    _setup_logging(cfg.log_file, args.verbose)
    lock = RunLock(cfg.state_file.with_suffix(".lock"))
    if not lock.acquire():
        log.info("Iný beh kalsync ešte pracuje, končím.")
        return 0
    try:
        return _run(cfg, args)
    except Exception:
        log.exception("Beh kalsync zlyhal.")
        if args.notify:
            notify("kalsync: chyba", "Synchronizácia zlyhala, pozri kalsync.log.")
        return 1
    finally:
        lock.release()


def _run(cfg, args) -> int:

    now = datetime.now(timezone.utc)
    w_start, w_end = _window(cfg.days_ahead)
    state = State(cfg.state_file)
    sender = cfg.smtp.sender if cfg.smtp else None
    ropts = ReadOptions(w_start, w_end, cfg.include_tentative, cfg.include_all_day,
                        ignore_senders=[sender] if sender else [])

    busy: dict[str, list[Interval]] = {}
    failed: set[str] = set()
    for src in cfg.sources:
        try:
            raw = read_source(src.readers, ropts)
        except Exception as exc:  # noqa: BLE001
            log.error("Zdroj %s sa nepodarilo prečítať: %s", src.id, exc)
            failed.add(src.id)
            continue
        clean = drop_own_echoes(raw, state.get(src.id))
        busy[src.id] = merge(clean)
        log.info("Zdroj %s: %d obsadených úsekov v najbližších %d dňoch.", src.id, len(busy[src.id]), cfg.days_ahead)

    conflicts = find_conflicts(busy)
    for a, b, iv in conflicts:
        log.warning("KOLÍZIA %s × %s: %s", a, b, _fmt(iv))
    if conflicts and args.notify:
        notify(f"kalsync: {len(conflicts)} kolízií",
                "\n".join(f"{a}×{b} {_fmt(iv)}" for a, b, iv in conflicts[:5]))

    dry_dir = Path(args.dry_run) if args.dry_run else None
    by_id = {s.id: s for s in cfg.sources}
    for target in cfg.sources:
        if target.writer is None:
            continue
        others = [s for s in cfg.sources if s.id != target.id]
        if any(o.id in failed for o in others):
            # bez úplných dát by sme zrušili platné bloky; radšej nič nemeníme
            log.warning("Cieľ %s preskakujem, lebo niektorý zdroj sa neprečítal.", target.id)
            continue
        desired = merge([iv for o in others for iv in busy.get(o.id, [])])
        plan = plan_for_target(target.id, desired, state.get(target.id), now, cfg.min_minutes)
        label = "+".join(o.label for o in others)
        color = by_id[others[0].id].color if len(others) == 1 else "#9E9E9E"
        title = cfg.block_title.format(label=label)
        log.info("Cieľ %s: +%d nových, -%d zrušených, %d bez zmeny.",
                 target.id, len(plan.create), len(plan.cancel), len(plan.keep))
        writer = make_writer(target.writer, cfg.smtp, dry_dir / target.id if dry_dir else None)
        try:
            new_blocks = writer.apply(plan, title, color, label)
        finally:
            writer.close()
        if not dry_dir:
            state.set(target.id, new_blocks)
    if not dry_dir:
        state.save()
    return 0


def cmd_check(args) -> int:
    cfg = load(args.config)
    _setup_logging(None, args.verbose)
    w_start, w_end = _window(cfg.days_ahead)
    state = State(cfg.state_file)
    sender = cfg.smtp.sender if cfg.smtp else None
    ropts = ReadOptions(w_start, w_end, cfg.include_tentative, cfg.include_all_day,
                        ignore_senders=[sender] if sender else [])
    busy = {}
    for src in cfg.sources:
        busy[src.id] = merge(drop_own_echoes(read_source(src.readers, ropts), state.get(src.id)))
        print(f"\n{src.id} ({src.label}): {len(busy[src.id])} obsadených úsekov")
        for iv in busy[src.id]:
            print("   ", _fmt(iv))
    conflicts = find_conflicts(busy)
    print(f"\nKolízie: {len(conflicts)}")
    for a, b, iv in conflicts:
        print(f"    {a} × {b}: {_fmt(iv)}")
    return 0


def cmd_set_password(args) -> int:
    import getpass

    import keyring

    cfg = load(args.config)
    if not cfg.smtp:
        print("V konfigurácii chýba sekcia [smtp].")
        return 1
    service = cfg.smtp.password_keyring or "kalsync"
    user = cfg.smtp.user or cfg.smtp.sender
    pw = getpass.getpass(f"Heslo k odosielacej schránke {user}: ")
    keyring.set_password(service, user, pw)
    print(f"Uložené (služba '{service}', používateľ '{user}').")
    if not cfg.smtp.password_keyring:
        print(f"Doplň do [smtp] riadok: password_keyring = \"{service}\"")
    return 0


def cmd_test_mail(args) -> int:
    """Pošle jeden skúšobný blok zajtra 23:00–23:15 na zadanú adresu a hneď ho zruší."""
    from datetime import datetime as _dt

    from .model import Block
    from .writers import EmailInviteWriter, build_message

    cfg = load(args.config)
    _setup_logging(None, args.verbose)
    local = _dt.now().astimezone()
    start = (local + timedelta(days=1)).replace(hour=23, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    blk = Block(Interval(start, start + timedelta(minutes=15)), "test-%d@kalsync" % int(local.timestamp()))
    w = EmailInviteWriter({"to": args.to}, cfg.smtp)
    try:
        w._send(build_message(blk, "REQUEST", "[TEST] Obsadené", "#9E9E9E", "TEST", cfg.smtp.sender, args.to))
        print(f"Skúšobná pozvánka odoslaná na {args.to} (zajtra 23:00–23:15). Over, či sa objavila v kalendári.")
        if args.cancel:
            blk.sequence = 1
            w._send(build_message(blk, "CANCEL", "[TEST] Obsadené", "#9E9E9E", "TEST", cfg.smtp.sender, args.to))
            print("Odoslané aj zrušenie.")
    finally:
        w.close()
    return 0


def cmd_outlook_accounts(args) -> int:
    from .outlook import _dispatch

    ns = _dispatch().GetNamespace("MAPI")
    print("Účty (Stores) v Outlooku, použi presný názov v account = \"...\":")
    for i in range(1, ns.Stores.Count + 1):
        print("   ", ns.Stores.Item(i).DisplayName)
    return 0


def cmd_status(args) -> int:
    cfg = load(args.config)
    state = State(cfg.state_file)
    for src in cfg.sources:
        blocks = state.get(src.id)
        print(f"{src.id}: {len(blocks)} blokov zapísaných kalsyncom")
        for b in blocks:
            print("   ", _fmt(b.interval))
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    p = argparse.ArgumentParser(prog="kalsync", description="Synchronizácia obsadenosti medzi kalendármi bez API.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-c", "--config", default=str(default_config_path()))
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="prečíta zdroje a zapíše bloky")
    r.add_argument("--dry-run", metavar="PRIEČINOK", help="nič neposiela, pozvánky uloží ako .eml do priečinka")
    r.add_argument("--notify", action="store_true", help="pri kolízii zobrazí upozornenie na ploche")
    r.set_defaults(fn=cmd_run)
    c = sub.add_parser("check", help="len vypíše obsadenosť a kolízie, nič nezapisuje")
    c.set_defaults(fn=cmd_check)
    s = sub.add_parser("status", help="vypíše bloky, ktoré kalsync zapísal")
    s.set_defaults(fn=cmd_status)
    sp = sub.add_parser("set-password", help="uloží heslo SMTP do Správcu poverení / kľúčenky")
    sp.set_defaults(fn=cmd_set_password)
    tm = sub.add_parser("test-mail", help="pošle jednu skúšobnú pozvánku")
    tm.add_argument("to", help="adresa, napr. tvoja firemná adresa u klienta")
    tm.add_argument("--cancel", action="store_true", help="hneď pošle aj zrušenie")
    tm.set_defaults(fn=cmd_test_mail)
    oa = sub.add_parser("outlook-accounts", help="(Windows) vypíše účty v klasickom Outlooku")
    oa.set_defaults(fn=cmd_outlook_accounts)
    args = p.parse_args(argv)
    args.config = str(Path(args.config).expanduser())
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
