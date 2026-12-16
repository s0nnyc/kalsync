"""Jadro: zlúčenie intervalov a rozdiel voči tomu, čo už bolo zapísané. Nevie nič o poskytovateľoch."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

from .model import Block, Interval, Plan


def merge(intervals: list[Interval], gap: timedelta = timedelta(0)) -> list[Interval]:
    """Zlúči prekrývajúce sa alebo nadväzujúce intervaly."""
    out: list[Interval] = []
    for iv in sorted(intervals):
        if out and iv.start <= out[-1].end + gap:
            last = out[-1]
            out[-1] = Interval(last.start, max(last.end, iv.end))
        else:
            out.append(iv)
    return out


def drop_own_echoes(intervals: list[Interval], own_blocks: list[Block]) -> list[Interval]:
    """Odstráni intervaly, ktoré sú iba ozvenou našich blokov v danom kalendári.

    Export „iba dostupnosť“ môže prepísať UID aj názov, preto porovnávame aj presný čas.
    """
    own = {b.interval for b in own_blocks}
    return [iv for iv in intervals if iv not in own]


def block_uid(target: str, iv: Interval) -> str:
    h = hashlib.sha1(f"{target}|{iv.key}".encode()).hexdigest()[:20]
    return f"{h}@kalsync"


def plan_for_target(target: str, desired: list[Interval], existing: list[Block], now: datetime,
                    min_minutes: int = 5) -> Plan:
    plan = Plan(target=target)
    desired = [iv for iv in desired if iv.end > now and (iv.end - iv.start) >= timedelta(minutes=min_minutes)]
    want = {iv.key: iv for iv in desired}
    have = {b.interval.key: b for b in existing}
    for key, b in have.items():
        if b.interval.end <= now:
            continue  # minulé bloky necháme tak a zo stavu vypadnú
        if key in want:
            plan.keep.append(b)
        else:
            plan.cancel.append(b)
    for key, iv in want.items():
        if key not in have:
            plan.create.append(Block(iv, block_uid(target, iv), 0))
    plan.create.sort(key=lambda b: b.interval)
    plan.cancel.sort(key=lambda b: b.interval)
    return plan
