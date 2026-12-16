#!/usr/bin/env python3
"""USAF RSTN Sagamore Hill Radio Solar Polarimeter (RSP) 1-second day-file helper.

Pure standard library. Network I/O is done by curl in the shell scripts; this
helper only parses what curl fetched.

Day file layout (NCEI rstn-1-second/docs/rstn-format-new.txt, 1999+ format),
as realized in every non-defective Sagamore Hill file of 2013-01..2015-05
(from 2015-06 on NCEI files use 8-character fields over a full 24 h day): gzip-compressed ASCII,
one line per second, CRLF line ends, every line exactly 74 characters:

    cols  1-4   station 'K7OL' (Sagamore Hill)
    cols  5-18  YYYYMMDDhhmmss (UT); date = file date, the next UT day
                (summer afternoons) or, for a few June 2013 files, the
                last seconds of the previous UT day
    cols 19-74  eight right-aligned 7-character integer fields, flux density
                in SFU at 245, 410, 610, 1415, 2695, 4995, 8800, 15400 MHz;
                a field of 7 blanks means "no reading" for that frequency.

The NCEI readme warns that column widths are not always respected, so this
helper treats the fixed-width layout as an *asserted* property: every line
must be 74 characters, every field must be blank or a right-aligned integer,
and the whitespace tokens of the line must equal the non-blank fields in
order. Any violation is fatal for the whole file (no column shifting, no
partial use). Only the 8800 and 15400 MHz fields are emitted.

Subcommands:
    parse-listing   list DDmonYY.k7o.gz names in an Apache month index page
    probe           check a candidate day from a head range + tail range
    validate        full validation of one downloaded .gz day file
    build           emit per-channel int16 samples, aux int32 time series and index
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "noaa_rstn_sagamore_hill_rsp_1s_flux_i16"
STATION = b"K7OL"
LINE_CHARS = 74
LINE_BYTES = LINE_CHARS + 2  # CRLF
FREQS_MHZ = (245, 410, 610, 1415, 2695, 4995, 8800, 15400)
FIELD0 = 18
FIELD_W = 7
# Emitted channels: frequency -> field index (0-based) in FREQS_MHZ.
CHANNELS = {8800: 6, 15400: 7}
SERIES_FLUX = {8800: "rsp_8800mhz_flux_sfu_i16", 15400: "rsp_15400mhz_flux_sfu_i16"}
SERIES_TIME = {8800: "rsp_8800mhz_time_utc_s_i32", 15400: "rsp_15400mhz_time_utc_s_i32"}
INT16_MIN, INT16_MAX = -32768, 32767
# Channel-day acceptance (identical in verify_samples.py):
MIN_VALUES = 1000   # a channel-day with fewer readings is an outage day
MIN_DISTINCT = 16   # fewer distinct values = stow/calibration-only day
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
SOURCE_COLUMNS = [
    "date",
    "filename",
    "url",
    "size_bytes",
    "last_modified",
    "gzip_crc32",
    "gzip_isize",
    "lines",
    "sha256",
]
FIELD_RE = re.compile(rb"^ *-?[0-9]+$")
NAME_RE = re.compile(r"^([0-9]{2})([a-z]{3})([0-9]{2})\.k7o\.gz$", re.IGNORECASE)


def die(message: str, code: int = 1) -> None:
    print(f"FATAL: {message}", file=sys.stderr)
    raise SystemExit(code)


def name_to_date(name: str) -> dt.date:
    m = NAME_RE.match(name)
    if not m:
        raise ValueError(f"not an RSTN 1-s day file name: {name}")
    return dt.date(2000 + int(m.group(3)), MONTHS.index(m.group(2).lower()) + 1, int(m.group(1)))


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header != SOURCE_COLUMNS:
        die(f"{path}: unexpected header {header}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != len(header):
            die(f"{path}: bad row {line!r}")
        rows.append(dict(zip(header, parts)))
    return rows


def parse_line(line: bytes, day: dt.date, where: str) -> tuple[int, list[int | None]]:
    """Validate one 74-char line; return (seconds since file-date 00 UT, 8 fields)."""
    if len(line) != LINE_CHARS:
        raise ValueError(f"{where}: line length {len(line)} != {LINE_CHARS}: {line[:80]!r}")
    if line[:4] != STATION:
        raise ValueError(f"{where}: station {line[:4]!r} != {STATION!r}")
    stamp = line[4:18]
    if not stamp.isdigit():
        raise ValueError(f"{where}: bad timestamp {stamp!r}")
    try:
        ldate = dt.date(int(stamp[0:4]), int(stamp[4:6]), int(stamp[6:8]))
    except ValueError as exc:
        raise ValueError(f"{where}: bad date {stamp!r}") from exc
    offset = (ldate - day).days
    # A local observing day runs past 00 UT in summer (+1); in June 2013 a few
    # files begin with the last seconds of the previous UT day (-1).
    if offset not in (-1, 0, 1):
        raise ValueError(f"{where}: line date {ldate} not within one day of file date {day}")
    hh, mi, ss = int(stamp[8:10]), int(stamp[10:12]), int(stamp[12:14])
    if hh > 23 or mi > 59 or ss > 59:
        raise ValueError(f"{where}: invalid time {stamp!r}")
    fields: list[int | None] = []
    texts: list[bytes] = []
    for k in range(8):
        raw = line[FIELD0 + FIELD_W * k:FIELD0 + FIELD_W * (k + 1)]
        if raw == b" " * FIELD_W:
            fields.append(None)
        elif FIELD_RE.match(raw):
            fields.append(int(raw))
            texts.append(raw.strip())
        else:
            raise ValueError(f"{where}: field {k} ({FREQS_MHZ[k]} MHz) not a right-aligned integer: {raw!r}")
    tokens = line.split()
    if tokens[1:] != texts or tokens[0] != line[:18]:
        raise ValueError(f"{where}: whitespace tokens disagree with the fixed-width fields: {line!r}")
    return offset * 86400 + hh * 3600 + mi * 60 + ss, fields


def split_lines(raw: bytes, label: str) -> list[bytes]:
    if len(raw) % LINE_BYTES:
        raise ValueError(f"{label}: decompressed length {len(raw)} not a multiple of {LINE_BYTES}")
    lines = raw.split(b"\r\n")
    if lines[-1] != b"":
        raise ValueError(f"{label}: file does not end with CRLF")
    lines = lines[:-1]
    if len(lines) * LINE_BYTES != len(raw):
        raise ValueError(f"{label}: stray CR/LF inside lines")
    return lines


def parse_day(raw: bytes, day: dt.date, label: str) -> dict:
    """Validate every line of a decompressed day file and collect the two channels."""
    lines = split_lines(raw, label)
    if not lines:
        raise ValueError(f"{label}: empty day file")
    out = {f: {"values": [], "times": [], "blank": 0} for f in CHANNELS}
    patterns: dict[str, int] = {}
    backsteps = 0
    dup = 0
    prev = None
    for i, line in enumerate(lines):
        t, fields = parse_line(line, day, f"{label} line {i + 1}")
        if prev is not None:
            if t < prev:
                backsteps += 1
            elif t == prev:
                dup += 1
        prev = t
        pat = "".join("_" if v is None else "x" for v in fields)
        patterns[pat] = patterns.get(pat, 0) + 1
        for f, k in CHANNELS.items():
            v = fields[k]
            if v is None:
                out[f]["blank"] += 1
            else:
                out[f]["values"].append(v)
                out[f]["times"].append(t)
    return {"lines": len(lines), "channels": out, "patterns": patterns,
            "time_backsteps": backsteps, "time_duplicates": dup}


def channel_day_status(values: list[int]) -> str:
    """'ok' or the exclusion reason; must match verify_samples.py."""
    if len(values) < MIN_VALUES:
        return f"too_few_values({len(values)}<{MIN_VALUES})"
    lo, hi = min(values), max(values)
    if lo < INT16_MIN or hi > INT16_MAX:
        return f"outside_int16({lo},{hi})"
    distinct = len(set(values))
    if distinct < MIN_DISTINCT:
        return f"degenerate({distinct}<{MIN_DISTINCT} distinct)"
    return "ok"


def gzip_trailer(gz: bytes) -> tuple[str, int]:
    crc, isize = struct.unpack("<II", gz[-8:])
    return f"{crc:08x}", isize


# ----------------------------------------------------------------- listing --

def cmd_parse_listing(args: argparse.Namespace) -> None:
    text = Path(args.html).read_text(encoding="utf-8", errors="replace")
    names = sorted(set(re.findall(r'href="([0-9]{2}[A-Za-z]{3}[0-9]{2}\.[kK]7[oO]\.gz)"', text)))
    for name in names:
        d = name_to_date(name)
        if d.year == args.year and d.month == args.month:
            print(name)


# ------------------------------------------------------------------- probe --

def cmd_probe(args: argparse.Namespace) -> None:
    """Print 'OK size lm crc isize lines' or 'BAD reason' for a candidate file."""
    day = name_to_date(args.name)
    hdr = Path(args.tail_headers).read_text(encoding="latin-1")
    m = re.findall(r"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)\s*$", hdr)
    lm = re.findall(r"(?im)^last-modified:\s*(.+?)\s*$", hdr)
    if not m or not lm:
        print("BAD\tno Content-Range/Last-Modified in tail response")
        return
    size = int(m[-1])
    tail = Path(args.tail_bin).read_bytes()
    if len(tail) != 8:
        print(f"BAD\ttail range returned {len(tail)} bytes")
        return
    crc, isize = gzip_trailer(tail)
    if isize % LINE_BYTES:
        print(f"BAD\tISIZE {isize} not a multiple of {LINE_BYTES}")
        return
    head = Path(args.head_bin).read_bytes()
    try:
        part = zlib.decompressobj(31).decompress(head)
    except zlib.error as exc:
        print(f"BAD\thead range is not gzip: {exc}")
        return
    complete = part[: (len(part) // LINE_BYTES) * LINE_BYTES]
    if len(complete) < LINE_BYTES:
        print("BAD\thead range decompressed to less than one line")
        return
    try:
        for i, line in enumerate(split_lines(complete, args.name)):
            parse_line(line, day, f"{args.name} head line {i + 1}")
    except ValueError as exc:
        print(f"BAD\t{exc}")
        return
    print(f"OK\t{size}\t{lm[-1]}\t{crc}\t{isize}\t{isize // LINE_BYTES}")


# ---------------------------------------------------------------- validate --

def validate_file(row: dict, gz_path: Path) -> tuple[bytes, dict]:
    name = row["filename"]
    gz = gz_path.read_bytes()
    if len(gz) != int(row["size_bytes"]):
        raise ValueError(f"{name}: size {len(gz)} != pinned {row['size_bytes']}")
    if gz[:2] != b"\x1f\x8b":
        raise ValueError(f"{name}: not a gzip file")
    crc, isize = gzip_trailer(gz)
    if crc != row["gzip_crc32"] or isize != int(row["gzip_isize"]):
        raise ValueError(f"{name}: gzip trailer {crc}/{isize} != pinned {row['gzip_crc32']}/{row['gzip_isize']}")
    if row["sha256"] not in ("", "-"):
        sha = hashlib.sha256(gz).hexdigest()
        if sha != row["sha256"]:
            raise ValueError(f"{name}: sha256 {sha} != pinned {row['sha256']}")
    raw = gzip.decompress(gz)  # also checks the CRC against the trailer
    if len(raw) != isize:
        raise ValueError(f"{name}: decompressed {len(raw)} bytes != ISIZE {isize}")
    day = dt.date.fromisoformat(row["date"])
    if name_to_date(name) != day:
        raise ValueError(f"{name}: file name does not match date {day}")
    parsed = parse_day(raw, day, name)
    if parsed["lines"] != int(row["lines"]):
        raise ValueError(f"{name}: {parsed['lines']} lines != pinned {row['lines']}")
    return raw, parsed


def cmd_validate(args: argparse.Namespace) -> None:
    rows = {r["filename"]: r for r in read_sources(Path(args.sources))}
    if args.filename not in rows:
        die(f"{args.filename} not in {args.sources}")
    try:
        _, parsed = validate_file(rows[args.filename], Path(args.gz))
    except (ValueError, OSError, EOFError, zlib.error) as exc:
        die(str(exc))
    ch = parsed["channels"]
    print(f"valid {args.filename} lines={parsed['lines']} "
          + " ".join(f"{f}MHz={len(ch[f]['values'])}(blank {ch[f]['blank']})" for f in CHANNELS))


# ------------------------------------------------------------------- build --

def cmd_build(args: argparse.Namespace) -> None:
    rows = read_sources(Path(args.sources))
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir)
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    for sid in list(SERIES_FLUX.values()) + list(SERIES_TIME.values()):
        d = samples_dir / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.iterdir():
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    index_rows = []
    per_day = []
    excluded = []
    totals = {f: {"samples": 0, "values": 0, "blank": 0} for f in CHANNELS}
    for n, row in enumerate(rows, 1):
        try:
            _, parsed = validate_file(row, downloads / row["filename"])
        except (ValueError, OSError, EOFError, zlib.error) as exc:
            die(str(exc))
        day = dt.date.fromisoformat(row["date"])
        stem = f"sagamore_hill_{day:%Y%m%d}"
        drec = {"date": row["date"], "filename": row["filename"], "lines": parsed["lines"],
                "time_backsteps": parsed["time_backsteps"], "time_duplicates": parsed["time_duplicates"],
                "blank_patterns": {k: v for k, v in parsed["patterns"].items() if k != "x" * 8},
                "channels": {}}
        for f in CHANNELS:
            ch = parsed["channels"][f]
            vals, times = ch["values"], ch["times"]
            status = channel_day_status(vals)
            crec = {"values": len(vals), "dropped_blank_rows": ch["blank"], "status": status}
            if vals:
                crec.update(min=min(vals), max=max(vals), distinct=len(set(vals)))
            drec["channels"][str(f)] = crec
            if status != "ok":
                excluded.append({"date": row["date"], "frequency_mhz": f, "reason": status})
                print(f"exclude {row['date']} {f} MHz: {status}")
                continue
            flux_rel = f"samples/{DATASET_ID}/{SERIES_FLUX[f]}/{stem}_{f}mhz.i16"
            time_rel = f"samples/{DATASET_ID}/{SERIES_TIME[f]}/{stem}_{f}mhz_time.i32"
            flux_bytes = struct.pack(f"<{len(vals)}h", *vals)
            time_bytes = struct.pack(f"<{len(times)}i", *times)
            (data_root / flux_rel).write_bytes(flux_bytes)
            (data_root / time_rel).write_bytes(time_bytes)
            common = {"dataset_id": DATASET_ID, "endianness": "little", "value_count": len(vals),
                      "date": row["date"], "frequency_mhz": f, "source_file": row["filename"],
                      "dropped_blank_rows": ch["blank"]}
            index_rows.append({**common, "series_id": SERIES_FLUX[f], "sample_path": flux_rel,
                               "role": "primary", "numeric_kind": "int", "bit_width": 16,
                               "element_size_bytes": 2, "sample_size_bytes": len(flux_bytes),
                               "min": min(vals), "max": max(vals)})
            index_rows.append({**common, "series_id": SERIES_TIME[f], "sample_path": time_rel,
                               "role": "auxiliary", "numeric_kind": "int", "bit_width": 32,
                               "element_size_bytes": 4, "sample_size_bytes": len(time_bytes),
                               "min": min(times), "max": max(times)})
            totals[f]["samples"] += 1
            totals[f]["values"] += len(vals)
            totals[f]["blank"] += ch["blank"]
        per_day.append(drec)
        if n % 50 == 0:
            print(f"built {n}/{len(rows)} days")

    index_rows.sort(key=lambda r: r["sample_path"])
    with index_path.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    series_totals = {}
    for sid in list(SERIES_FLUX.values()) + list(SERIES_TIME.values()):
        rs = [r for r in index_rows if r["series_id"] == sid]
        counts = sorted(r["value_count"] for r in rs)
        series_totals[sid] = {
            "sample_count": len(rs),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
            "total_values": sum(counts),
            "median_values": (counts[len(counts) // 2] + counts[(len(counts) - 1) // 2]) / 2 if counts else 0,
            "min_values": counts[0] if counts else 0,
            "max_values": counts[-1] if counts else 0,
        }
    stats = {"dataset_id": DATASET_ID, "days": len(rows), "excluded_channel_days": excluded,
             "series": series_totals, "channel_totals": {str(k): v for k, v in totals.items()},
             "per_day": per_day}
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for sid, t in series_totals.items():
        print(f"{sid}: samples={t['sample_count']} bytes={t['total_size_bytes']} values={t['total_values']} "
              f"median={t['median_values']} min={t['min_values']} max={t['max_values']}")
    print(f"excluded channel-days: {len(excluded)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("parse-listing")
    p.add_argument("--html", required=True)
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--month", type=int, required=True)
    p = sub.add_parser("probe")
    p.add_argument("--name", required=True)
    p.add_argument("--head-bin", required=True)
    p.add_argument("--tail-bin", required=True)
    p.add_argument("--tail-headers", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--sources", required=True)
    p.add_argument("--filename", required=True)
    p.add_argument("--gz", required=True)
    p = sub.add_parser("build")
    for a in ("--sources", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(a, required=True)
    args = ap.parse_args()
    {"parse-listing": cmd_parse_listing, "probe": cmd_probe, "validate": cmd_validate,
     "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
