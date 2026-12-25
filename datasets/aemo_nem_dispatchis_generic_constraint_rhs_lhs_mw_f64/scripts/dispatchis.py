"""Decode one AEMO PUBLIC_DISPATCHIS_YYYYMMDD.zip trading-day archive.

The daily archive nests one PUBLIC_DISPATCHIS_<YYYYMMDDHHMM>_<seq>.zip per
5-minute dispatch interval; each nested zip holds one AEMO MMS CSV (C/I/D
rows).  This module extracts the DISPATCH.CONSTRAINT (version 5) table, keeps
INTERVENTION = 0 rows, and returns RHS and LHS in interval time order, then
published constraint order within each interval.

Pure standard library; nested zips are read from memory (io.BytesIO).  Any
structural surprise raises DecodeError: there is no silent substitution,
padding or row dropping other than the INTERVENTION filter.
"""

from __future__ import annotations

import datetime as dt
import io
import math
import re
import zipfile

TABLE_VERSION = "5"
REQUIRED_COLUMNS = ("SETTLEMENTDATE", "RUNNO", "CONSTRAINTID", "INTERVENTION", "RHS", "LHS")
MEMBER_RE = re.compile(r"^PUBLIC_DISPATCHIS_(\d{12})_(\d{16})\.zip$")
CSV_RE = re.compile(r"^PUBLIC_DISPATCHIS_(\d{12})_(\d{16})\.CSV$", re.IGNORECASE)
# Decimal text; AEMO writes tiny magnitudes (< 1e-4, e.g. LHS 5E-05) in
# scientific notation, which is accepted and parsed by float() unchanged.
DECIMAL_RE = re.compile(r"^-?\d+(\.\d+)?([Ee][-+]?\d+)?$")


class DecodeError(Exception):
    pass


def interval_label(stamp: str) -> str:
    """'202603010005' -> '2026/03/01 00:05:00' (AEMO SETTLEMENTDATE text)."""
    return f"{stamp[0:4]}/{stamp[4:6]}/{stamp[6:8]} {stamp[8:10]}:{stamp[10:12]}:00"


def expected_window(day: str) -> tuple[str, str]:
    """Interval-ending stamps covered by the daily file: (day 00:05, day+1 00:00]."""
    d = dt.datetime.strptime(day, "%Y%m%d")
    first = d + dt.timedelta(minutes=5)
    last = d + dt.timedelta(days=1)
    return first.strftime("%Y%m%d%H%M"), last.strftime("%Y%m%d%H%M")


def parse_report(text: str, stamp: str) -> dict:
    """Parse one nested 5-minute CSV; return kept rows and counters."""
    lines = text.splitlines()
    if not lines or not lines[0].startswith("C,"):
        raise DecodeError(f"{stamp}: missing C header line")
    last = lines[-1].split(",")
    if len(last) != 3 or last[0] != "C" or last[1] != '"END OF REPORT"':
        raise DecodeError(f"{stamp}: missing END OF REPORT trailer")
    if int(last[2]) != len(lines):
        raise DecodeError(f"{stamp}: END OF REPORT count {last[2]} != {len(lines)} lines")
    cols = None
    ids: list[str] = []
    rhs: list[float] = []
    lhs: list[float] = []
    seen: set[str] = set()
    intervention_rows = 0
    for line in lines:
        if line.startswith("I,DISPATCH,CONSTRAINT,"):
            parts = line.split(",")
            if parts[3] != TABLE_VERSION:
                raise DecodeError(f"{stamp}: DISPATCH.CONSTRAINT version {parts[3]} != {TABLE_VERSION}")
            if cols is not None:
                raise DecodeError(f"{stamp}: duplicate DISPATCH.CONSTRAINT header")
            names = parts[4:]
            missing = [c for c in REQUIRED_COLUMNS if c not in names]
            if missing:
                raise DecodeError(f"{stamp}: CONSTRAINT header lacks {missing}")
            cols = {name: 4 + i for i, name in enumerate(names)}
            width = len(parts)
            continue
        if not line.startswith("D,DISPATCH,CONSTRAINT,"):
            continue
        if cols is None:
            raise DecodeError(f"{stamp}: CONSTRAINT data row before its header")
        parts = line.split(",")
        if len(parts) != width:
            raise DecodeError(f"{stamp}: CONSTRAINT row has {len(parts)} fields, header {width}: {line[:120]}")
        if parts[3] != TABLE_VERSION:
            raise DecodeError(f"{stamp}: CONSTRAINT row version {parts[3]}")
        if parts[cols["SETTLEMENTDATE"]].strip('"') != interval_label(stamp):
            raise DecodeError(f"{stamp}: row SETTLEMENTDATE {parts[cols['SETTLEMENTDATE']]} outside report interval")
        flag = parts[cols["INTERVENTION"]]
        if flag == "1":
            intervention_rows += 1
            continue
        if flag != "0":
            raise DecodeError(f"{stamp}: INTERVENTION={flag!r}")
        cid = parts[cols["CONSTRAINTID"]]
        if not cid or cid in seen:
            raise DecodeError(f"{stamp}: empty or repeated CONSTRAINTID {cid!r}")
        seen.add(cid)
        pair = []
        for key in ("RHS", "LHS"):
            raw = parts[cols[key]]
            if not DECIMAL_RE.match(raw):
                raise DecodeError(f"{stamp}: {cid} {key}={raw!r} is not a decimal number")
            value = float(raw)
            if not math.isfinite(value):
                raise DecodeError(f"{stamp}: {cid} {key} not finite")
            pair.append(value)
        ids.append(cid)
        rhs.append(pair[0])
        lhs.append(pair[1])
    return {"ids": ids, "rhs": rhs, "lhs": lhs, "intervention_rows": intervention_rows,
            "has_table": cols is not None}


def decode_day(path: str, day: str) -> dict:
    """Decode the daily archive; return per-interval kept rows in time order."""
    first, last = expected_window(day)
    with zipfile.ZipFile(path) as outer:
        members = []
        for info in outer.infolist():
            m = MEMBER_RE.match(info.filename)
            if not m:
                raise DecodeError(f"{day}: unexpected outer member {info.filename!r}")
            members.append((m.group(1), m.group(2), info.filename))
        members.sort()
        stamps = [m[0] for m in members]
        if len(set(stamps)) != len(stamps):
            raise DecodeError(f"{day}: duplicate interval reports in outer zip")
        if not members:
            raise DecodeError(f"{day}: empty outer zip")
        if stamps[0] < first or stamps[-1] > last:
            raise DecodeError(f"{day}: interval stamps {stamps[0]}..{stamps[-1]} outside ({first}..{last})")
        intervals = []
        for stamp, seq, name in members:
            blob = outer.read(name)  # CRC32 checked by zipfile
            with zipfile.ZipFile(io.BytesIO(blob)) as inner:
                infos = inner.infolist()
                if len(infos) != 1:
                    raise DecodeError(f"{name}: expected one CSV, got {[i.filename for i in infos]}")
                cm = CSV_RE.match(infos[0].filename)
                if not cm or cm.group(1) != stamp:
                    raise DecodeError(f"{name}: unexpected CSV member {infos[0].filename!r}")
                text = inner.read(infos[0]).decode("latin-1")
            rep = parse_report(text, stamp)
            rep["stamp"] = stamp
            rep["seq"] = seq
            intervals.append(rep)
    return {"day": day, "intervals": intervals, "first": first, "last": last}


def flatten(decoded: dict) -> tuple[list[float], list[float]]:
    rhs: list[float] = []
    lhs: list[float] = []
    for rep in decoded["intervals"]:
        rhs.extend(rep["rhs"])
        lhs.extend(rep["lhs"])
    return rhs, lhs


def day_stats(decoded: dict) -> dict:
    reps = decoded["intervals"]
    rows = [len(r["rhs"]) for r in reps]
    return {
        "day": decoded["day"],
        "interval_reports": len(reps),
        "missing_intervals": 288 - len(reps),
        "intervals_without_constraint_table": sum(1 for r in reps if not r["has_table"]),
        "first_interval": reps[0]["stamp"],
        "last_interval": reps[-1]["stamp"],
        "rows": sum(rows),
        "rows_per_interval_min": min(rows),
        "rows_per_interval_max": max(rows),
        "intervention_rows_dropped": sum(r["intervention_rows"] for r in reps),
    }
