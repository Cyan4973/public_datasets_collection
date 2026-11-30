#!/usr/bin/env python3
"""NOAA NGS GRAV-D airborne full-field gravity: download checks and build.

Pure standard library.  Subcommands:

  listing-check    every pinned zip still listed in its /pub/grav-d/<BLOCK>/ dir
  check-downloads  zip structure, pinned main-member CRC32/sizes, sha256, head rows
  build            emit one little-endian float64 sample per contiguous 1 Hz
                   segment (>= MIN_EPOCHS) of each survey flight line

Row layout of the main *_Gravity_Data_*.txt member (whitespace separated):
  line_id  time  latitude  longitude  ellipsoid_height_m  full_field_gravity_mGal  [extra]
where `time` is either seconds-of-day (old layout, e.g. `78969`) or
YYYYMMDDhhmmssSSS (new layout, e.g. `20170619011414000`).  Four old-layout
blocks carry an undocumented 7th column (an anomaly-like quantity); it is
ignored.  Only column 6 (index 5) is emitted.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import hashlib
import io
import json
import os
import re
import shutil
import struct
import sys
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "noaa_ngs_gravd_airborne_full_field_gravity_f64"
SERIES_ID = "gravd_full_field_gravity_f64"
BASE_URL = "https://geodesy.noaa.gov/pub/grav-d"
MIN_EPOCHS = 1000              # segments shorter than this are dropped
GRAV_MIN_CENTS = 96_000_000    # 960,000.00 mGal: below => treated as missing/sentinel
GRAV_MAX_CENTS = 99_000_000    # 990,000.00 mGal: above => treated as missing/sentinel
DAY_MS = 86_400_000

GRAV_RE = re.compile(r"^(\d+)(?:\.(\d*))?$")
SOD_RE = re.compile(r"^(\d+)(?:\.(\d{1,3}))?$")


class RegimeError(Exception):
    """Pinned block violates the 1 Hz / 0.01 mGal regime: the pin list is wrong."""


def read_sources(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SystemExit(f"FATAL: empty sources file {path}")
    seen = set()
    for r in rows:
        if r["block"] in seen:
            raise SystemExit(f"FATAL: duplicate block {r['block']} in sources")
        seen.add(r["block"])
        if not re.fullmatch(rf"NGS_GRAVD_Block_{r['block']}_BETA\d\.zip", r["zip_name"]):
            raise SystemExit(f"FATAL: unexpected zip name {r['zip_name']}")
        if not re.search(r"_Gravity_Data_(BETA\d|v1)\.txt$", r["main_member"]) or "Supplement" in r["main_member"]:
            raise SystemExit(f"FATAL: main member is not a main gravity data file: {r['main_member']}")
    return rows


# ---------------------------------------------------------------- parsing

def parse_time_ms(tok: str) -> tuple[int, bool]:
    """Return (milliseconds, is_seconds_of_day)."""
    if len(tok) == 17 and tok.isdigit():
        y, mo, d = int(tok[0:4]), int(tok[4:6]), int(tok[6:8])
        hh, mm, ss, ms = int(tok[8:10]), int(tok[10:12]), int(tok[12:14]), int(tok[14:17])
        if not (1 <= mo <= 12 and 1 <= d <= 31 and hh < 24 and mm < 60 and ss < 61 and y >= 2000):
            raise RegimeError(f"bad timestamp {tok!r}")
        return calendar.timegm((y, mo, d, hh, mm, ss, 0, 0, 0)) * 1000 + ms, False
    m = SOD_RE.match(tok)
    if not m:
        raise RegimeError(f"bad time token {tok!r}")
    frac = (m.group(2) or "").ljust(3, "0")
    return int(m.group(1)) * 1000 + int(frac), True


def parse_gravity_cents(tok: str) -> int | None:
    """Exact 0.01 mGal code, or None when missing/sentinel.

    Raises RegimeError if the value carries nonzero digits below 0.01 mGal.
    """
    m = GRAV_RE.match(tok)
    if not m:
        return None  # NaN, '-999', empty, garbage => missing
    ip, frac = int(m.group(1)), m.group(2) or ""
    # range first (sentinels may sit off the lattice), then the lattice check
    if ip * 100 < GRAV_MIN_CENTS or ip * 100 > GRAV_MAX_CENTS or (ip * 100 == GRAV_MAX_CENTS and frac.strip("0")):
        return None
    if frac[2:].strip("0"):
        raise RegimeError(f"gravity {tok!r} is off the 0.01 mGal lattice")
    return ip * 100 + int(frac[:2].ljust(2, "0"))


def segment_block(block: str, lines) -> tuple[list[dict], dict]:
    """Split one block's main file into contiguous 1 Hz segments.

    Returns (segments, stats).  Each segment: line_id, ordinal (0-based among
    all segments of that line id, including dropped short ones), start_ms,
    values (list of source tokens' float values), cents (list of int).
    A segment breaks at a line-id change, a missing/sentinel gravity value, or
    any time step other than +1 s (seconds-of-day midnight wrap allowed).
    Sub-second steps mean a high-rate (20 Hz) regime: RegimeError.
    """
    stats = {"rows": 0, "header_rows": 0, "missing_rows": 0, "gap_breaks": 0,
             "duplicate_time_breaks": 0, "backward_time_breaks": 0,
             "line_ids": 0, "segments_total": 0, "segments_kept": 0,
             "segments_dropped_short": 0, "epochs_dropped_short": 0,
             "columns": {}, "time_layouts": {}}
    segments: list[dict] = []
    ordinal: dict[str, int] = {}
    seen_lines: set[str] = set()
    cur = None
    prev_line = None
    prev_ms = None
    prev_sod = None

    def close():
        nonlocal cur
        if cur is not None:
            stats["segments_total"] += 1
            if len(cur["cents"]) >= MIN_EPOCHS:
                stats["segments_kept"] += 1
                segments.append(cur)
            else:
                stats["segments_dropped_short"] += 1
                stats["epochs_dropped_short"] += len(cur["cents"])
        cur = None

    seen_data = False
    for lineno, raw in enumerate(lines, 1):
        s = raw.strip()
        if not s:
            continue
        f = s.split()
        if not f[0].startswith(block) or len(f[0]) <= 4 or not f[0].isalnum():
            if not seen_data:
                stats["header_rows"] += 1
                continue
            raise RegimeError(f"{block} line {lineno}: unexpected row {s[:80]!r}")
        if len(f) not in (6, 7):
            raise RegimeError(f"{block} line {lineno}: {len(f)} columns")
        seen_data = True
        stats["rows"] += 1
        stats["columns"][str(len(f))] = stats["columns"].get(str(len(f)), 0) + 1
        line_id = f[0]
        t_ms, sod = parse_time_ms(f[1])
        layout = "seconds_of_day" if sod else "yyyymmddhhmmssSSS"
        stats["time_layouts"][layout] = stats["time_layouts"].get(layout, 0) + 1
        cents = parse_gravity_cents(f[5])

        brk = False
        if line_id != prev_line:
            brk = True
            if line_id not in seen_lines:
                seen_lines.add(line_id)
                stats["line_ids"] += 1
        else:
            dt = t_ms - prev_ms
            if sod and prev_sod and dt < 0 and 0 < dt + DAY_MS <= 1000:
                dt += DAY_MS  # seconds-of-day midnight wrap
            if dt != 1000:
                if 0 < dt < 1000:
                    raise RegimeError(f"{block} line {lineno}: sub-second step {dt} ms (high-rate block)")
                brk = True
                if dt == 0:
                    stats["duplicate_time_breaks"] += 1
                elif dt < 0:
                    stats["backward_time_breaks"] += 1
                else:
                    stats["gap_breaks"] += 1
        prev_line, prev_ms, prev_sod = line_id, t_ms, sod

        if cents is None:
            stats["missing_rows"] += 1
            close()
            continue
        if brk or cur is None:
            close()
            k = ordinal.get(line_id, 0)
            ordinal[line_id] = k + 1
            cur = {"line_id": line_id, "ordinal": k, "start_ms": t_ms, "sod": sod, "cents": [], "values": []}
        v = float(f[5])
        if round(v * 100) != cents:
            raise RegimeError(f"{block} line {lineno}: float round-trip mismatch {f[5]!r}")
        cur["cents"].append(cents)
        cur["values"].append(v)
    close()
    if stats["rows"] == 0:
        raise RegimeError(f"{block}: no data rows")
    return segments, stats


def iter_member_lines(zip_path: Path, member: str):
    with zipfile.ZipFile(zip_path) as zf:
        with zf.open(member) as fh:
            for raw in io.TextIOWrapper(fh, encoding="latin-1", newline=None):
                yield raw


# ---------------------------------------------------------------- download checks

def cmd_listing_check(a) -> None:
    rows = read_sources(Path(a.sources))
    newer = []
    for r in rows:
        p = Path(a.listing_dir) / f"{r['block']}.html"
        text = p.read_text(encoding="latin-1")
        if f'href="{r["zip_name"]}"' not in text:
            raise SystemExit(f"FATAL: pinned {r['zip_name']} no longer listed in {BASE_URL}/{r['block']}/")
        pinned_rel = int(re.search(r"_BETA(\d)\.zip$", r["zip_name"]).group(1))
        rels = [int(x) for x in re.findall(rf'href="NGS_GRAVD_Block_{r["block"]}_BETA(\d)\.zip"', text)]
        if max(rels) > pinned_rel:
            newer.append(f"{r['block']}:BETA{max(rels)}")
    print(f"listing_check=ok blocks={len(rows)}")
    if newer:
        print("WARNING: newer releases listed upstream (recipe stays on its pins): " + ", ".join(newer))


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_check_downloads(a) -> None:
    rows = read_sources(Path(a.sources))
    zdir = Path(a.downloads) / "zips"
    bad = []
    record = []
    license_checked: list[str] = []
    for r in rows:
        p = zdir / r["zip_name"]
        try:
            if not p.exists():
                raise ValueError("missing")
            if p.stat().st_size != int(r["zip_size_bytes"]):
                raise ValueError(f"size {p.stat().st_size} != pinned {r['zip_size_bytes']}")
            digest = sha256_file(p)
            if r["zip_sha256"] and digest != r["zip_sha256"]:
                raise ValueError(f"sha256 {digest} != pinned {r['zip_sha256']}")
            with zipfile.ZipFile(p) as zf:
                info = zf.getinfo(r["main_member"])
                if "%08x" % info.CRC != r["member_crc32"]:
                    raise ValueError(f"member CRC {info.CRC:08x} != pinned {r['member_crc32']}")
                if info.file_size != int(r["member_uncompressed_bytes"]) or info.compress_size != int(r["member_compressed_bytes"]):
                    raise ValueError("member sizes differ from pins")
                crc = 0
                n = 0
                head = []
                with zf.open(info) as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        crc = zlib.crc32(chunk, crc)
                        n += len(chunk)
                        if len(head) < 1:
                            head.append(chunk[:200000])
                if n != info.file_size or "%08x" % crc != r["member_crc32"]:
                    raise ValueError("member inflate/CRC check failed")
                # License evidence shipped inside the data object: FGDC/ISO metadata.
                for name in zf.namelist():
                    if re.search(r"metadata", name, re.I):
                        meta = zf.read(name).decode("latin-1")
                        m = (re.search(r"Access[_ ]Constraints:\s*([^\s|<]+)", meta)
                             or re.search(r"<data-access-constraints>\s*([^<\s]+)", meta))
                        if m:
                            if m.group(1).rstrip(".") != "None":
                                raise ValueError(f"metadata access constraint {m.group(1)!r} != None")
                            license_checked.append(r["block"])
                        break
            lines = head[0].decode("latin-1").splitlines()[:-1]
            segs, st = segment_block(r["block"], lines)  # head rows parse, 1 Hz, lattice
            if st["rows"] < 100:
                raise ValueError(f"head parse found only {st['rows']} rows")
            record.append((r["block"], r["zip_name"], digest))
            print(f"ok {r['block']} {r['zip_name']} sha256={digest} head_rows={st['rows']}")
        except (ValueError, KeyError, zipfile.BadZipFile, RegimeError) as e:
            bad.append(f"{r['block']}: {e}")
            if a.delete_bad and p.exists():
                p.unlink()
    with open(Path(a.downloads) / "sha256.tsv", "w", encoding="utf-8") as fh:
        for b, z, d in record:
            fh.write(f"{b}\t{z}\t{d}\n")
    if bad:
        raise SystemExit("FATAL: invalid downloads:\n  " + "\n  ".join(bad))
    if len(license_checked) < len(rows) // 2:
        raise SystemExit(f"FATAL: only {len(license_checked)} zips carry an 'Access constraints: None' metadata record")
    print(f"check_downloads=ok zips={len(record)} metadata_access_constraints_none={len(license_checked)}")


# ---------------------------------------------------------------- build

def cmd_build(a) -> None:
    rows = read_sources(Path(a.sources))
    data_root = Path(a.data_root)
    zdir = Path(a.downloads) / "zips"
    out_root = data_root / "samples" / DATASET_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_root, idx_dir):
        if d.exists():
            shutil.rmtree(d)
    idx_dir.mkdir(parents=True)
    flt_dir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    block_stats = {}
    for r in rows:
        p = zdir / r["zip_name"]
        if not p.exists():
            raise SystemExit(f"FATAL: missing local zip {p}; run download.sh")
        try:
            segs, st = segment_block(r["block"], iter_member_lines(p, r["main_member"]))
        except RegimeError as e:
            raise SystemExit(f"FATAL: {e}")
        bdir = out_root / SERIES_ID / r["block"]
        bdir.mkdir(parents=True, exist_ok=True)
        kept_values = 0
        for s in segs:
            name = f"{s['line_id']}_s{s['ordinal']:02d}.bin"
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{r['block']}/{name}"
            buf = struct.pack(f"<{len(s['values'])}d", *s["values"])
            (data_root / rel).write_bytes(buf)
            stored = struct.unpack(f"<{len(s['values'])}d", buf)
            kept_values += len(stored)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(buf), "value_count": len(stored),
                "block": r["block"], "release": re.search(r"(BETA\d)\.zip$", r["zip_name"]).group(1),
                "source_zip": r["zip_name"], "source_member": r["main_member"],
                "line_id": s["line_id"], "segment_ordinal": s["ordinal"],
                "start_time_ms": s["start_ms"],
                "start_time_kind": "seconds_of_day_ms" if s["sod"] else "unix_epoch_ms",
                "min": min(stored), "max": max(stored),
            })
        st["values_kept"] = kept_values
        block_stats[r["block"]] = st
        print(f"{r['block']}: rows={st['rows']} lines={st['line_ids']} segments_kept={st['segments_kept']} "
              f"dropped_short={st['segments_dropped_short']} gaps={st['gap_breaks']} missing={st['missing_rows']} "
              f"values={kept_values}", flush=True)
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "blocks": len(rows),
        "samples": len(index_rows), "values": sum(counts),
        "bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0, "max_values": counts[-1] if counts else 0,
        "lines_with_kept_segments": len({(r["block"], r["line_id"]) for r in index_rows}),
        "per_block": block_stats,
    }
    with open(flt_dir / "ingest_stats.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(f"build summary: blocks={summary['blocks']} samples={summary['samples']} values={summary['values']} "
          f"bytes={summary['bytes']} median_values={summary['median_values']} "
          f"min_values={summary['min_values']} max_values={summary['max_values']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("listing-check"); p.add_argument("--sources", required=True); p.add_argument("--listing-dir", required=True)
    p = sub.add_parser("check-downloads"); p.add_argument("--sources", required=True); p.add_argument("--downloads", required=True)
    p.add_argument("--delete-bad", action="store_true")
    p = sub.add_parser("build"); p.add_argument("--sources", required=True); p.add_argument("--downloads", required=True)
    p.add_argument("--data-root", required=True)
    a = ap.parse_args()
    {"listing-check": cmd_listing_check, "check-downloads": cmd_check_downloads, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
