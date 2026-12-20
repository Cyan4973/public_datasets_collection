#!/usr/bin/env python3
"""Validate HiSPARC Event Summary Data TSV payloads (one station-day each).

Usage:
  validate_download.py inventory SOURCES
  validate_download.py file SOURCES STATION DATE PATH   (PATH: .tsv or .tsv.gz)
  validate_download.py summary SOURCES DOWNLOAD_DIR

A payload is accepted only if:
  * it is ASCII, its 29-line '#' header matches the publicdb template exactly
    (station line '# Station: (<n>) <name>', '# Data taken from <D> 00:00:00 to
    <D+1> 00:00:00', the CC BY-SA 4.0 license line and every column-definition
    line), and it ends with the '# Finished downloading.' trailer (truncation
    guard);
  * every data row has 23 tab-separated fields, integer timestamp and
    nanoseconds with 0 <= nanoseconds < 1e9, a timestamp inside [D, D+1);
  * the data row count equals the pinned num_events of sources.tsv (API
    /api/station/<n>/num_events/<Y>/<M>/<D>/ at discovery time);
  * when sources.tsv pins bytes/sha256 (of the raw TSV; '-' = not pinned
    yet), they match.
Integer parsing only; no floats.
"""
import calendar
import datetime
import gzip
import hashlib
import json
import re
import sys
from pathlib import Path

LICENSE_LINE = "# HiSPARC data is licensed under Creative Commons Attribution-ShareAlike 4.0."
TRAILER = "# Finished downloading."
HEADER_TEMPLATE = [
    "# Event Summary Data",
    "#",
    None,  # station line
    "#",
    None,  # data taken from ... line
    "#",
    LICENSE_LINE,
    "#",
    "#",
    "# This data contains the following columns:",
    "#",
    "# date:                time of event [GPS calendar date]",
    "# time:                time of event [GPS time of day]",
    "# timestamp:           time of event [UNIX timestamp]",
    "# nanoseconds:         time of event [number of nanoseconds after timestamp]",
    "# pulseheights (4x):   maximum signal pulseheight [ADC]",
    "# integral (4x):       integral of the signal [ADC.sample]",
    "# number_of_mips (4x): estimate for the number of particles in the detector",
    "# arrival_times (4x):  relative time of arrival of the first particle in the detector [ns]",
    "# trigger_time:        relative time of the trigger timestamp [ns]",
    "# zenith:              reconstructed shower axis zenith angle [deg]",
    "# azimuth:             reconstructed shower axis azimuth angle [deg]",
    "#",
    "# Values of -1 for detectors 3 and 4 indicate that the station only has",
    "# two detectors.  Values of -999 indicate a problem in the analysis of",
    "# that particular event.  This may be the result from noise in the",
    "# signal or not enough data for reconstruction.",
    "#",
    "#",
]
INT_RE = re.compile(r"^-?[0-9]+$")
NCOL = 23


def load_sources(path):
    lines = Path(path).read_text().splitlines()
    hdr = lines[0].split("\t")
    if hdr != ["station", "date", "num_events", "bytes", "sha256"]:
        raise SystemExit(f"bad sources header {hdr}")
    rows = []
    for ln in lines[1:]:
        f = ln.split("\t")
        if len(f) != 5:
            raise SystemExit(f"bad sources row {ln!r}")
        r = dict(zip(hdr, f))
        for k in ("bytes", "sha256"):
            if r[k] == "-":
                r[k] = ""  # not pinned yet
        rows.append(r)
    return rows


def day_bounds(date):
    d = datetime.date.fromisoformat(date)
    t0 = calendar.timegm(d.timetuple())
    return d, t0, t0 + 86400


def next_day(date):
    return (datetime.date.fromisoformat(date) + datetime.timedelta(days=1)).isoformat()


def read_raw(path):
    p = Path(path)
    data = p.read_bytes()
    if p.name.endswith(".gz"):
        data = gzip.decompress(data)
    return data


def check_payload(data, station, date, num_events, bytes_pin="", sha_pin=""):
    """Return dict of stats; raise ValueError on any defect."""
    if bytes_pin and int(bytes_pin) != len(data):
        raise ValueError(f"size {len(data)} != pinned {bytes_pin}")
    sha = hashlib.sha256(data).hexdigest()
    if sha_pin and sha_pin != sha:
        raise ValueError(f"sha256 {sha} != pinned {sha_pin}")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as e:
        raise ValueError(f"non-ASCII payload: {e}")
    if text.endswith("\n"):
        text = text[:-1]
    lines = text.split("\n")
    if len(lines) < len(HEADER_TEMPLATE) + 1 or lines[-1] != TRAILER:
        raise ValueError("missing '# Finished downloading.' trailer (truncated payload?)")
    d, t0, t1 = day_bounds(date)
    nxt = d + datetime.timedelta(days=1)
    for i, exp in enumerate(HEADER_TEMPLATE):
        got = lines[i]
        if i == 2:
            if not re.fullmatch(rf"# Station: \({station}\) .+", got):
                raise ValueError(f"station line {got!r}")
        elif i == 4:
            want = f"# Data taken from {d.isoformat()} 00:00:00 to {nxt.isoformat()} 00:00:00"
            if got != want:
                raise ValueError(f"range line {got!r} != {want!r}")
        elif got != exp:
            raise ValueError(f"header line {i + 1} {got!r} != {exp!r}")
    body = lines[len(HEADER_TEMPLATE):-1]
    n = 0
    for ln in body:
        f = ln.split("\t")
        if len(f) != NCOL:
            raise ValueError(f"row {n}: {len(f)} fields")
        if not INT_RE.match(f[2]) or not INT_RE.match(f[3]):
            raise ValueError(f"row {n}: non-integer timestamp/nanoseconds {f[2]!r} {f[3]!r}")
        ts, ns = int(f[2]), int(f[3])
        if not (0 <= ns < 1_000_000_000):
            raise ValueError(f"row {n}: nanoseconds {ns} out of range")
        if not (t0 <= ts < t1):
            raise ValueError(f"row {n}: timestamp {ts} outside [{t0},{t1})")
        n += 1
    if n != int(num_events):
        raise ValueError(f"row count {n} != pinned num_events {num_events}")
    return {"rows": n, "bytes": len(data), "sha256": sha, "station_line": lines[2]}


def main():
    mode = sys.argv[1]
    rows = load_sources(sys.argv[2])
    if mode == "inventory":
        keys = {(r["station"], r["date"]) for r in rows}
        if len(keys) != len(rows):
            raise SystemExit("duplicate station-day in sources.tsv")
        for r in rows:
            day_bounds(r["date"])
            if int(r["num_events"]) < 20000:
                raise SystemExit(f"num_events below 20000: {r}")
        print(f"inventory ok: {len(rows)} station-days, {len({r['station'] for r in rows})} stations, "
              f"{sum(int(r['num_events']) for r in rows)} events pinned, "
              f"{sum(1 for r in rows if r['sha256'])} sha256 pinned")
    elif mode == "file":
        station, date, path = sys.argv[3], sys.argv[4], sys.argv[5]
        match = [r for r in rows if r["station"] == station and r["date"] == date]
        if len(match) != 1:
            raise SystemExit(f"{station} {date} not in sources")
        r = match[0]
        try:
            st = check_payload(read_raw(path), station, date, r["num_events"], r["bytes"], r["sha256"])
        except ValueError as e:
            print(f"INVALID {station} {date} {path}: {e}", file=sys.stderr)
            sys.exit(2)
        print(f"valid {station} {date} rows={st['rows']} bytes={st['bytes']} sha256={st['sha256']}")
    elif mode == "summary":
        ddir = Path(sys.argv[3])
        inv = []
        for r in rows:
            p = ddir / r["station"] / f"{r['date']}.tsv.gz"
            data = read_raw(p)
            inv.append({"station": int(r["station"]), "date": r["date"], "rows": int(r["num_events"]),
                        "tsv_bytes": len(data), "tsv_sha256": hashlib.sha256(data).hexdigest(),
                        "gz_bytes": p.stat().st_size})
        (ddir / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")
        print(f"summary: {len(inv)} files, raw TSV {sum(x['tsv_bytes'] for x in inv)} B, "
              f"gz {sum(x['gz_bytes'] for x in inv)} B -> {ddir / 'download_inventory.json'}")
    else:
        raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
