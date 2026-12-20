#!/usr/bin/env python3
"""CFTC legacy futures-only Commitments of Traders: validate, build, verify.

Pure standard library. Subcommands:
  check-zip <path> <year>   semantic validation of one downloaded annual zip
  build                     emit u32 samples + samples.jsonl from local zips
  verify                    independently re-derive and check every sample

One sample = one published column of one annual file deacotYYYY.zip
(member Annual.TXT / annual.txt), in native file row order. Scope is
1998-2025: before 1998 CFTC reported grain positions in thousand bushels.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import statistics
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "cftc_legacy_cot_futures_open_interest_u32"
N_COLUMNS = 129
MIN_ROWS = 1000
U32_MAX = 0xFFFFFFFF

# series_id -> exact stripped, case-folded CFTC header name
SERIES = [
    ("cot_open_interest_all_u32", "open interest (all)"),
    ("cot_noncommercial_long_all_u32", "noncommercial positions-long (all)"),
    ("cot_noncommercial_spreading_all_u32", "noncommercial positions-spreading (all)"),
]
DATE_HEADER = "as of date in form yyyy-mm-dd"
MARKET_CODE_HEADER = "cftc contract market code"
MARKET_NAME_HEADER = "market and exchange names"
UNITS_HEADER = "contract units"
FIRST_YEAR, LAST_YEAR = 1998, 2025
# 1,000-bushel contracts whose CFTC unit label is "thousand bushels": for these
# the published figure equals the contract count. Any other row labelled in
# thousand bushels would be a bushel-denominated (non-contract) value: fatal.
THOUSAND_BUSHEL_ALLOWLIST = frozenset({
    "CORN - MIDAMERICA COMMODITY EXCHANGE",
    "SOYBEANS - MIDAMERICA COMMODITY EXCHANGE",
    "MINI SOYBEANS - CHICAGO BOARD OF TRADE",
})
DIGITS = re.compile(r"[0-9]+")
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
# Annual.TXT (1986-2002), annual_2007.txt (2007 only), annual.txt (others)
MEMBER_RE = re.compile(r"annual(_\d{4})?\.txt", re.IGNORECASE)


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            rows.append(row)
    for r in rows:
        if not re.fullmatch(r"[0-9a-f]{64}", r["sha256"]):
            fail(f"sources.tsv: year {r['year']} has no valid sha256 pin")
    years = [int(r["year"]) for r in rows]
    if years != list(range(FIRST_YEAR, LAST_YEAR + 1)):
        fail(f"sources.tsv must list {FIRST_YEAR}..{LAST_YEAR} exactly (pre-1998 grain rows are in "
             f"thousand bushels, not contracts), got {years[:3]}..{years[-3:]}")
    return rows


def open_member(zip_path: Path) -> tuple[str, str]:
    """Return (member_name, decoded text) of the single annual.txt member."""
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        fail(f"{zip_path.name}: not a zip archive ({exc})")
    with zf:
        infos = zf.infolist()
        if len(infos) != 1 or not MEMBER_RE.fullmatch(infos[0].filename):
            fail(f"{zip_path.name}: expected exactly one member annual[_YYYY].txt, got {[i.filename for i in infos]}")
        bad = zf.testzip()
        if bad is not None:
            fail(f"{zip_path.name}: CRC failure in {bad}")
        raw = zf.read(infos[0])
    # Market names are ASCII in practice; latin-1 never fails and is byte-transparent.
    return infos[0].filename, raw.decode("latin-1")


def parse_table(zip_path: Path, year: int) -> dict:
    """Parse one annual file; return per-series integer lists in native row order."""
    member, text = open_member(zip_path)
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        fail(f"{zip_path.name}: empty member")
    names = [h.strip().lower() for h in header]
    if len(names) != N_COLUMNS:
        fail(f"{zip_path.name}: header has {len(names)} columns, expected {N_COLUMNS}")
    for _, col in SERIES:
        if names.count(col) != 1:
            fail(f"{zip_path.name}: header column {col!r} found {names.count(col)} times")
    col_idx = {sid: names.index(col) for sid, col in SERIES}
    date_idx = names.index(DATE_HEADER)
    code_idx = names.index(MARKET_CODE_HEADER)
    for col in (MARKET_NAME_HEADER, UNITS_HEADER):
        if names.count(col) != 1:
            fail(f"{zip_path.name}: header column {col!r} found {names.count(col)} times")
    name_idx = names.index(MARKET_NAME_HEADER)
    units_idx = names.index(UNITS_HEADER)
    allowlisted_tb = 0
    values = {sid: [] for sid, _ in SERIES}
    dates_outside = 0
    markets = set()
    n = 0
    for lineno, row in enumerate(reader, start=2):
        if not row or (len(row) == 1 and not row[0].strip()):
            continue  # trailing blank line
        if len(row) != N_COLUMNS:
            fail(f"{zip_path.name}:{lineno}: {len(row)} fields, expected {N_COLUMNS}")
        m = DATE_RE.fullmatch(row[date_idx].strip())
        if not m:
            fail(f"{zip_path.name}:{lineno}: bad report date {row[date_idx]!r}")
        if int(m.group(1)) != year:
            dates_outside += 1
        markets.add(row[code_idx].strip())
        if "thousand bushels" in row[units_idx].lower():
            market = row[name_idx].strip()
            if market not in THOUSAND_BUSHEL_ALLOWLIST:
                fail(f"{zip_path.name}:{lineno}: market {market!r} reported in {row[units_idx].strip()!r} "
                     f"(bushel-denominated, not a contract count)")
            allowlisted_tb += 1
        for sid, idx in col_idx.items():
            cell = row[idx].strip()
            if not DIGITS.fullmatch(cell):
                fail(f"{zip_path.name}:{lineno}: {sid} non-integer/blank/negative cell {row[idx]!r}")
            v = int(cell)
            if v > U32_MAX:
                fail(f"{zip_path.name}:{lineno}: {sid} value {v} exceeds u32")
            values[sid].append(v)
        n += 1
    if n < MIN_ROWS:
        fail(f"{zip_path.name}: only {n} data rows (< {MIN_ROWS})")
    if dates_outside:
        fail(f"{zip_path.name}: {dates_outside} rows dated outside {year}")
    return {"member": member, "rows": n, "markets": len(markets), "values": values,
            "thousand_bushel_allowlisted_rows": allowlisted_tb}


def pack_u32(vals: list[int]) -> bytes:
    return struct.pack(f"<{len(vals)}I", *vals)


def cmd_check_zip(args: argparse.Namespace) -> None:
    info = parse_table(Path(args.path), int(args.year))
    oi = info["values"]["cot_open_interest_all_u32"]
    print(f"ok year={args.year} member={info['member']} rows={info['rows']} "
          f"markets={info['markets']} oi_min={min(oi)} oi_max={max(oi)} "
          f"thousand_bushel_allowlisted_rows={info['thousand_bushel_allowlisted_rows']}")


def paths(args: argparse.Namespace) -> dict:
    root = Path(args.repo_root) / args.data_dir
    return {
        "root": root,
        "downloads": root / "downloads" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "stats": root / "filtered" / DATASET_ID / "build_stats.json",
    }


def cmd_build(args: argparse.Namespace) -> None:
    p = paths(args)
    sources = read_sources(Path(args.sources))
    for sid, _ in SERIES:
        d = p["samples"] / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["stats"].parent.mkdir(parents=True, exist_ok=True)
    index_rows = []
    per_year = []
    for src in sources:
        year = int(src["year"])
        zpath = p["downloads"] / src["filename"]
        if not zpath.is_file():
            fail(f"missing download {zpath}")
        if zpath.stat().st_size != int(src["size_bytes"]):
            fail(f"{zpath.name}: size {zpath.stat().st_size} != pinned {src['size_bytes']}")
        got = hashlib.sha256(zpath.read_bytes()).hexdigest()
        if got != src["sha256"]:
            fail(f"{zpath.name}: sha256 {got} != pinned {src['sha256']}")
        info = parse_table(zpath, year)
        per_year.append({"year": year, "member": info["member"], "rows": info["rows"], "markets": info["markets"],
                         "thousand_bushel_allowlisted_rows": info["thousand_bushel_allowlisted_rows"]})
        for sid, _ in SERIES:
            vals = info["values"][sid]
            if min(vals) == max(vals):
                fail(f"{sid} {year}: constant sample")
            blob = pack_u32(vals)
            rel = Path("samples") / DATASET_ID / sid / f"deacot{year}.bin"
            (p["root"] / rel).write_bytes(blob)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel.as_posix(),
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(blob),
                "value_count": len(vals),
                "source_year": year,
                "source_file": src["filename"],
                "source_member": info["member"],
                "min": min(vals),
                "max": max(vals),
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
        print(f"built year={year} rows={info['rows']} markets={info['markets']} "
              f"thousand_bushel_allowlisted_rows={info['thousand_bushel_allowlisted_rows']}")
    with p["index"].open("w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    totals = {}
    for sid, _ in SERIES:
        rs = [r for r in index_rows if r["series_id"] == sid]
        totals[sid] = {"sample_count": len(rs), "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
                       "value_count": sum(r["value_count"] for r in rs)}
    stats = {"dataset_id": DATASET_ID, "years": per_year, "series": totals,
             "total_rows": sum(y["rows"] for y in per_year),
             "thousand_bushel_allowlist": sorted(THOUSAND_BUSHEL_ALLOWLIST),
             "thousand_bushel_allowlisted_rows_total": sum(y["thousand_bushel_allowlisted_rows"] for y in per_year)}
    p["stats"].write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    for sid, t in totals.items():
        print(f"series {sid} samples={t['sample_count']} bytes={t['total_size_bytes']} values={t['value_count']}")


def cmd_verify(args: argparse.Namespace) -> None:
    p = paths(args)
    sources = read_sources(Path(args.sources))
    manifest = tomllib.loads((Path(args.recipe_dir) / "manifest.toml").read_text())
    man_series = {s["id"]: s for s in manifest["series"]}
    if set(man_series) != {sid for sid, _ in SERIES}:
        fail(f"manifest series {sorted(man_series)} != expected")
    rows = [json.loads(l) for l in p["index"].read_text().splitlines() if l.strip()]
    by_key = {}
    for r in rows:
        for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count"):
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, "uint", 32, "little", 4):
            fail(f"bad index typing {r['sample_path']}")
        key = (r["series_id"], r["source_year"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r
    if len(rows) != len(SERIES) * len(sources):
        fail(f"index has {len(rows)} rows, expected {len(SERIES) * len(sources)}")
    # independent re-derivation from the zips (header lookup by name, own unpack path)
    digests = {sid: set() for sid, _ in SERIES}
    counts = {sid: [] for sid, _ in SERIES}
    sizes = {sid: 0 for sid, _ in SERIES}
    for src in sources:
        year = int(src["year"])
        zpath = p["downloads"] / src["filename"]
        if zpath.stat().st_size != int(src["size_bytes"]):
            fail(f"{zpath.name}: size changed")
        if hashlib.sha256(zpath.read_bytes()).hexdigest() != src["sha256"]:
            fail(f"{zpath.name}: sha256 changed")
        with zipfile.ZipFile(zpath) as zf:
            (info,) = zf.infolist()
            lines = re.split(r"\r?\n", zf.read(info).decode("latin-1"))
        hdr = [h.strip().lower() for h in next(csv.reader([lines[0]]))]
        data = [rec for rec in csv.reader(lines[1:]) if rec and any(c.strip() for c in rec)]
        ui, mi = hdr.index("contract units"), hdr.index("market and exchange names")
        for rec in data:
            if "THOUSAND BUSHELS" in rec[ui].upper() and rec[mi].strip() not in {
                    "CORN - MIDAMERICA COMMODITY EXCHANGE",
                    "SOYBEANS - MIDAMERICA COMMODITY EXCHANGE",
                    "MINI SOYBEANS - CHICAGO BOARD OF TRADE"}:
                fail(f"{zpath.name}: {rec[mi].strip()!r} in thousand bushels (not a contract count)")
        for sid, col in SERIES:
            ci = hdr.index(col)
            expect = []
            for rec in data:
                cell = rec[ci].strip()
                if not cell.isdigit() or not cell.isascii():
                    fail(f"{zpath.name}: {sid} invalid cell {cell!r}")
                expect.append(int(cell))
            r = by_key.get((sid, year))
            if r is None:
                fail(f"no index row for {sid} {year}")
            fpath = p["root"] / r["sample_path"]
            blob = fpath.read_bytes()
            if len(blob) != r["sample_size_bytes"] or len(blob) != 4 * r["value_count"]:
                fail(f"{fpath}: size mismatch vs index")
            got = list(struct.unpack(f"<{len(blob) // 4}I", blob))
            if got != expect:
                fail(f"{fpath}: values differ from source column {col!r}")
            if min(got) == max(got):
                fail(f"{fpath}: constant sample")
            if len(set(got)) < 50:
                fail(f"{fpath}: degenerate ({len(set(got))} distinct values)")
            if r.get("min") != min(got) or r.get("max") != max(got):
                fail(f"{fpath}: index min/max mismatch")
            h = hashlib.sha256(blob).hexdigest()
            if r.get("sha256") != h:
                fail(f"{fpath}: sha256 mismatch vs index")
            digests[sid].add(h)
            counts[sid].append(len(got))
            sizes[sid] += len(blob)
    for sid, _ in SERIES:
        if len(digests[sid]) != len(sources):
            fail(f"{sid}: duplicate samples")
        med = statistics.median(counts[sid])
        if med < 1000:
            fail(f"{sid}: median sample values {med} < 1000")
        ms = man_series[sid]
        if ms["sample_count"] != len(counts[sid]) or ms["total_size_bytes"] != sizes[sid]:
            fail(f"{sid}: manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                 f"!= realized {len(counts[sid])}/{sizes[sid]}")
        print(f"verified {sid} samples={len(counts[sid])} bytes={sizes[sid]} median_values={med}")
    # cross-series: identical row counts per year, and no two series byte-identical in a year
    for src in sources:
        year = int(src["year"])
        vc = {by_key[(sid, year)]["value_count"] for sid, _ in SERIES}
        hs = [by_key[(sid, year)]["sha256"] for sid, _ in SERIES]
        if len(vc) != 1:
            fail(f"{year}: series value counts differ {vc}")
        if len(set(hs)) != len(hs):
            fail(f"{year}: two series byte-identical")
    print(f"verify ok samples={len(rows)} bytes={sum(sizes.values())}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-zip")
    c.add_argument("path")
    c.add_argument("year")
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--sources", required=True)
        s.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    {"check-zip": cmd_check_zip, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
