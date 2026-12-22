#!/usr/bin/env python3
"""Météo-France SIM2 daily SWI -> int16 milli-SWI samples (pure stdlib).

Subcommands:
  check  validate local QUOT_SIM2_<year>.csv.gz files against sources.tsv
         (exact size, S3 ETag = MD5 or multipart MD5, gzip magic, exact
         29-column header); write the years that need (re)fetching.
  build  decode every pinned year into one little-endian int16 sample of
         SWI * 1000 (exact, signed int16) in native file order (cell-major, then date).
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import sys
from array import array
import multiprocessing
from pathlib import Path

DATASET_ID = "meteofrance_sim2_daily_soil_wetness_index_milli_u16"
SERIES_ID = "sim2_swi_milli_i16"
HEADER = (
    b"LAMBX;LAMBY;DATE;PRENEI;PRELIQ;T;FF;Q;DLI;SSI;HU;EVAP;ETP;PE;SWI;SSWI_10J;"
    b"DRAINC;RUNC;RESR_NEIGE;RESR_NEIGE6;HTEURNEIGE;HTEURNEIGE6;HTEURNEIGEX;"
    b"SNOW_FRAC;ECOULEMENT;WG_RACINE;WGI_RACINE;TINF_H;TSUP_H"
)
HEADER_FIELDS = HEADER.split(b";")
SWI_COL = HEADER_FIELDS.index(b"SWI")
N_FIELDS = len(HEADER_FIELDS)
EXPECTED_CELLS = 9892
MIN_THREE_DECIMAL_FRACTION = 0.80
# Plausibility bounds on SWI*1000 (int16-safe); observed -79..2128 in 1959-2022.
MIN_MILLI = -1000
MAX_MILLI = 5000
MIB = 1 << 20


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    assert head == ["year", "key", "size_bytes", "etag", "last_modified"], head
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        r = dict(zip(head, line.split("\t")))
        r["year"] = int(r["year"])
        r["size_bytes"] = int(r["size_bytes"])
        rows.append(r)
    return rows


def local_name(year: int) -> str:
    return f"QUOT_SIM2_{year}.csv.gz"


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        while chunk := fh.read(8 * MIB):
            h.update(chunk)
    return h.hexdigest()


def multipart_etag(path: Path, part_size: int) -> str:
    digests = []
    with path.open("rb") as fh:
        while chunk := fh.read(part_size):
            digests.append(hashlib.md5(chunk).digest())
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


def etag_matches(path: Path, size: int, etag: str) -> bool:
    if "-" not in etag:
        return file_md5(path) == etag
    nparts = int(etag.split("-")[1])
    # Try whole-MiB part sizes consistent with the part count, 8 MiB first.
    cands = [p for p in range(1, 1025) if -(-size // (p * MIB)) == nparts]
    cands.sort(key=lambda p: (p != 8, p))
    for p in cands[:16]:
        if multipart_etag(path, p * MIB) == etag:
            return True
    return False


def header_ok(path: Path) -> bool:
    with path.open("rb") as fh:
        if fh.read(2) != b"\x1f\x8b":
            return False
    with gzip.open(path, "rb") as fh:
        return fh.readline().rstrip(b"\r\n") == HEADER


def cmd_check(args: argparse.Namespace) -> int:
    rows = read_sources(args.sources)
    bad = []
    for r in rows:
        p = args.download_dir / local_name(r["year"])
        reason = None
        if not p.exists():
            reason = "missing"
        elif p.stat().st_size != r["size_bytes"]:
            reason = f"size {p.stat().st_size} != {r['size_bytes']}"
        elif not etag_matches(p, r["size_bytes"], r["etag"]):
            reason = "etag mismatch"
        elif not header_ok(p):
            reason = "bad gzip magic or header"
        if reason:
            print(f"check year={r['year']} INVALID: {reason}")
            if p.exists() and reason != "missing":
                p.unlink()
            bad.append(str(r["year"]))
        else:
            print(f"check year={r['year']} ok size={r['size_bytes']} etag={r['etag']}")
    args.missing_out.write_text("".join(y + "\n" for y in bad))
    return 0


class DecodeError(Exception):
    """Fatal decode problem (a plain Exception so Pool workers report it)."""


def parse_milli(tok: bytes) -> tuple[int, int]:
    """Exact decimal parse of an SWI token (optional leading '-') -> (milli value, decimals)."""
    neg = tok.startswith(b"-")
    if neg:
        tok = tok[1:]
    ip, dot, fp = tok.partition(b".")
    if not ip or not ip.isdigit():
        raise ValueError(f"bad SWI integer part {tok!r}")
    if dot:
        if not (1 <= len(fp) <= 3) or not fp.isdigit():
            raise ValueError(f"bad SWI fraction {tok!r}")
    v = int(ip) * 1000 + (int(fp.ljust(3, b"0")) if dot else 0)
    if neg:
        v = -v
    if not MIN_MILLI <= v <= MAX_MILLI:
        raise ValueError(f"SWI outside plausible milli range [{MIN_MILLI}, {MAX_MILLI}] {tok!r}")
    return v, len(fp) if dot else 0


def year_dates(year: int) -> list[bytes]:
    d = dt.date(year, 1, 1)
    out = []
    while d.year == year:
        out.append(d.strftime("%Y%m%d").encode())
        d += dt.timedelta(days=1)
    return out


def decode_year(task: tuple[int, str, str]) -> dict:
    year, src, dst = task
    dates = year_dates(year)
    ndays = len(dates)
    cache: dict[bytes, tuple[int, int]] = {}
    dec_hist = [0, 0, 0, 0]
    trailing_zero = 0
    negative = 0
    out = array("h")
    seen = set()
    cell = None
    k = 0
    rows = 0
    with gzip.open(src, "rb") as fh:
        if fh.readline().rstrip(b"\r\n") != HEADER:
            raise DecodeError(f"{year}: header mismatch")
        for line in fh:
            line = line.rstrip(b"\r\n")
            if not line:
                raise DecodeError(f"{year}: blank line at row {rows + 1}")
            if line.count(b";") != N_FIELDS - 1:
                raise DecodeError(f"{year}: row {rows + 1} has wrong field count")
            f = line.split(b";", SWI_COL + 1)
            key = (f[0], f[1])
            if key != cell:
                if cell is not None and k != ndays:
                    raise DecodeError(f"{year}: cell {cell} has {k} dates, expected {ndays}")
                if key in seen:
                    raise DecodeError(f"{year}: cell {key} not contiguous")
                seen.add(key)
                cell = key
                k = 0
            if k >= ndays or f[2] != dates[k]:
                raise DecodeError(f"{year}: cell {key} date {f[2]!r} at position {k} breaks the daily sequence")
            k += 1
            tok = f[SWI_COL]
            hit = cache.get(tok)
            if hit is None:
                if not tok:
                    raise DecodeError(f"{year}: blank SWI at cell {key} date {f[2]!r}")
                try:
                    hit = parse_milli(tok)
                except ValueError as exc:
                    raise DecodeError(f"{year}: {exc} at cell {key} date {f[2]!r}")
                cache[tok] = hit
            out.append(hit[0])
            if hit[0] < 0:
                negative += 1
            dec_hist[hit[1]] += 1
            if hit[1] > 0 and tok.endswith(b"0"):
                trailing_zero += 1
            rows += 1
    if cell is not None and k != ndays:
        raise DecodeError(f"{year}: last cell {cell} has {k} dates, expected {ndays}")
    if len(seen) != EXPECTED_CELLS:
        raise DecodeError(f"{year}: {len(seen)} cells, expected {EXPECTED_CELLS}")
    frac3 = dec_hist[3] / rows
    if frac3 < MIN_THREE_DECIMAL_FRACTION:
        raise DecodeError(f"{year}: only {frac3:.3f} of SWI tokens carry 3 decimals; precision regime differs")
    if sys.byteorder != "little":
        out.byteswap()
    raw = out.tobytes()
    tmp = Path(dst + ".tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, dst)
    vals = sorted(cache.values())
    return {
        "year": year,
        "rows": rows,
        "cells": len(seen),
        "days": ndays,
        "min": min(out),
        "max": max(out),
        "distinct": len({v for v, _ in vals}),
        "decimals_hist": dec_hist,
        "three_decimal_fraction": round(frac3, 5),
        "untrimmed_trailing_zero_tokens": trailing_zero,
        "negative_values": negative,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
    }


def cmd_build(args: argparse.Namespace) -> int:
    root = args.data_root
    rows = read_sources(args.sources)
    dl = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idir = root / "index" / DATASET_ID
    fdir = root / "filtered" / DATASET_ID
    for d in (sdir, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)
    wanted = {f"QUOT_SIM2_{r['year']}.bin" for r in rows}
    for stale in sdir.iterdir():
        if stale.name not in wanted:
            stale.unlink()
    tasks = []
    for r in rows:
        src = dl / local_name(r["year"])
        if not src.exists() or src.stat().st_size != r["size_bytes"]:
            raise SystemExit(f"missing or wrong-size download {src}; run download.sh")
        tasks.append((r["year"], str(src), str(sdir / f"QUOT_SIM2_{r['year']}.bin")))
    workers = max(1, min(len(tasks), args.workers or (os.cpu_count() or 2)))
    if workers == 1:
        stats = [decode_year(t) for t in tasks]
    else:
        with multiprocessing.get_context("fork").Pool(workers) as pool:
            stats = pool.map(decode_year, tasks, chunksize=1)
    stats.sort(key=lambda s: s["year"])
    with (idir / "samples.jsonl").open("w") as fh:
        for s in stats:
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/QUOT_SIM2_{s['year']}.bin"
            fh.write(json.dumps({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": s["bytes"],
                "value_count": s["rows"],
                "source_file": local_name(s["year"]),
                "year": s["year"],
                "cells": s["cells"],
                "days": s["days"],
                "min": s["min"],
                "max": s["max"],
                "distinct_values": s["distinct"],
                "negative_values": s["negative_values"],
                "sha256": s["sha256"],
            }) + "\n")
            print(f"year={s['year']} cells={s['cells']} days={s['days']} values={s['rows']} "
                  f"min={s['min']} max={s['max']} neg={s['negative_values']} distinct={s['distinct']} dec={s['decimals_hist']}")
    total_vals = sum(s["rows"] for s in stats)
    total_bytes = sum(s["bytes"] for s in stats)
    (fdir / "build_stats.json").write_text(json.dumps({
        "samples": len(stats), "values": total_vals, "bytes": total_bytes, "per_year": stats,
    }, indent=1) + "\n")
    print(f"built samples={len(stats)} values={total_vals} bytes={total_bytes}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--sources", type=Path, required=True)
    c.add_argument("--download-dir", type=Path, required=True)
    c.add_argument("--missing-out", type=Path, required=True)
    b = sub.add_parser("build")
    b.add_argument("--sources", type=Path, required=True)
    b.add_argument("--data-root", type=Path, required=True)
    b.add_argument("--workers", type=int, default=0)
    a = ap.parse_args()
    return cmd_check(a) if a.cmd == "check" else cmd_build(a)


if __name__ == "__main__":
    raise SystemExit(main())
