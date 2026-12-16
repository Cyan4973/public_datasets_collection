#!/usr/bin/env python3
"""Plan, validate, build and verify per-slot MEV relay builder-bid value samples.

Subcommands
  footer-len TAIL8               print the FileMetaData length from the last 8 bytes
  plan FOOTER SIZE               validate a daily footer, choose the middle row group,
                                 print `row_group<TAB>column<TAB>start<TAB>length` lines
  check DATE_DIR SIZE            decode the five fetched column chunks of one day
                                 (download-time semantic validation)
  build / verify                 see README.md

Pure standard library (Python >= 3.14 for compression.zstd).
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import shutil
import statistics
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xatu_pq as pq  # noqa: E402

DATASET_ID = "xatu_mev_relay_builder_bid_value_wei_u64"
SERIES_ID = "bid_value_wei_u64"
COLUMNS = [  # name, physical type, FLBA width
    ("slot", pq.INT32, None),
    ("relay_name", pq.BYTE_ARRAY, None),
    ("builder_pubkey", pq.BYTE_ARRAY, None),
    ("timestamp_ms", pq.INT64, None),
    ("value", pq.FLBA, 32),
]
MIN_BIDS = 100  # interior slots with fewer distinct bids are treated as scraper gaps
TS_MIN = 1_726_000_000_000  # 2024-09-10 UTC, ms
TS_MAX = 1_830_000_000_000  # 2027-12 UTC, ms
U64 = 1 << 64


def ts_ok(t: int) -> bool:
    return TS_MIN <= t <= TS_MAX


def die(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


def read_dates(recipe_dir: Path):
    out = []
    for line in (recipe_dir / "dates.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        date, rpath, size, etag, lastmod = line.split("\t")
        out.append({"date": date, "path": rpath, "size": int(size), "etag": etag, "last_modified": lastmod})
    return out


# -------------------------------------------------------------------- plan --


def plan(footer: bytes, size: int):
    """Validate the footer; return (meta, schema, row_groups, k, interior_slots)."""
    meta = pq.parse_footer(footer)
    meta_start = size - len(footer)
    sch = pq.top_level_schema(meta)
    for name, ptype, width in COLUMNS:
        el = sch.get(name)
        if el is None:
            die(f"column {name} missing from schema")
        if el.get(1) != ptype or el.get(3, 0) != 0 or (width and el.get(2) != width):
            die(f"column {name} has unexpected schema element {el}")
    rgs = pq.row_groups(meta)
    if len(rgs) < 3 or meta[3] <= 0 or sum(r["num_rows"] for r in rgs) != meta[3]:
        die(f"unexpected row-group layout: {len(rgs)} groups, {meta[3]} rows")
    ranges = []
    for r in rgs:
        s = r["columns"]["slot"]
        if s["stat_min"] is None or s["stat_max"] is None or len(s["stat_min"]) != 4:
            die("slot column chunk without min/max statistics")
        r["slot_min"] = struct.unpack("<i", s["stat_min"])[0]
        r["slot_max"] = struct.unpack("<i", s["stat_max"])[0]
        ranges.append((r["slot_min"], r["slot_max"]))
    k = len(rgs) // 2
    rg = rgs[k]
    for name, _, _ in COLUMNS:
        c = rg["columns"][name]
        if c["codec"] not in (0, 6):
            die(f"{name}: unsupported codec {c['codec']}")
        if c["num_values"] != rg["num_rows"]:
            die(f"{name}: num_values {c['num_values']} != row-group rows {rg['num_rows']}")
        if c["start"] < 4 or c["start"] + c["compressed"] > meta_start:
            die(f"{name}: chunk range outside the data region")
    lo, hi = rg["slot_min"], rg["slot_max"]
    interior = []
    for s in range(lo + 1, hi):  # first and last slot of the group may be shared with neighbours
        if any(a <= s <= b for j, (a, b) in enumerate(ranges) if j != k):
            continue
        interior.append(s)
    if not interior:
        die("no interior slot in the chosen row group")
    return meta, sch, rgs, k, interior


def cmd_footer_len(a) -> int:
    print(pq.footer_length(Path(a.tail8).read_bytes()))
    return 0


def cmd_plan(a) -> int:
    footer = Path(a.footer).read_bytes()
    _, _, rgs, k, interior = plan(footer, a.size)
    for name, _, _ in COLUMNS:
        c = rgs[k]["columns"][name]
        print(f"{k}\t{name}\t{c['start']}\t{c['compressed']}")
    print(f"# row_groups={len(rgs)} chosen={k} rows={rgs[k]['num_rows']} slots={rgs[k]['slot_min']}..{rgs[k]['slot_max']} interior={len(interior)}", file=sys.stderr)
    return 0


# ------------------------------------------------------------------ decode --


def load_day(date_dir: Path, size: int):
    footer = (date_dir / "footer.bin").read_bytes()
    _, sch, rgs, k, interior = plan(footer, size)
    rg = rgs[k]
    cols = {}
    for name, _, _ in COLUMNS:
        c = rg["columns"][name]
        p = date_dir / f"rg{k}.{name}.bin"
        buf = p.read_bytes()
        if len(buf) != c["compressed"]:
            die(f"{p}: {len(buf)} B, footer says {c['compressed']}")
        cols[name] = pq.read_chunk(buf, c, sch[name])
    n = rg["num_rows"]
    for name in cols:
        if len(cols[name]) != n:
            die(f"{date_dir.name}: {name} decoded {len(cols[name])} values, expected {n}")
    sl = cols["slot"]
    if min(sl) != rg["slot_min"] or max(sl) != rg["slot_max"]:
        die(f"{date_dir.name}: decoded slot range differs from footer statistics")
    # Isolated rows with an implausible timestamp_ms (seen: 2025-02-01 slot 10965716, one Ultra Sound
    # bid with timestamp_ms = 0) make their slot's receipt order undefined; such slots are skipped and
    # counted at build time. Widespread bad timestamps mean a broken chunk and abort.
    nbad = sum(1 for t in cols["timestamp_ms"] if not ts_ok(t))
    if nbad > 0.01 * n:
        die(f"{date_dir.name}: {nbad}/{n} timestamp_ms values outside the plausible range")
    if any(len(v) != 32 for v in cols["value"]):
        die(f"{date_dir.name}: value entries are not 32 bytes")
    if any(not r for r in cols["relay_name"]) or any(not b.startswith(b"0x") for b in cols["builder_pubkey"]):
        die(f"{date_dir.name}: empty relay_name or malformed builder_pubkey")
    return k, rg, interior, cols


def cmd_check(a) -> int:
    d = Path(a.date_dir)
    k, rg, interior, cols = load_day(d, a.size)
    over = sum(1 for v in cols["value"] if any(v[8:]))
    badts = sum(1 for t in cols["timestamp_ms"] if not ts_ok(t))
    print(f"chunk_validation=ok {d.name} row_group={k} rows={rg['num_rows']} interior_slots={len(interior)} "
          f"relays={len(set(cols['relay_name']))} values_ge_2^64={over} bad_timestamp_rows={badts}")
    return 0


# ------------------------------------------------------------------- build --


def derive_slots_build(interior, cols):
    """Set-based dedup per slot, then deterministic sort. Returns {slot: (sorted rows, raw count)}."""
    want = set(interior)
    per = collections.defaultdict(set)
    raw = collections.Counter()
    for s, r, b, t, v in zip(cols["slot"], cols["relay_name"], cols["builder_pubkey"], cols["timestamp_ms"], cols["value"]):
        if s in want:
            per[s].add((t, v, r, b))
            raw[s] += 1
    out = {}
    for s in interior:
        rows = per.get(s)
        if not rows:
            continue
        rows = sorted(((t, int.from_bytes(v, "little"), r, b) for t, v, r, b in rows))
        out[s] = (rows, raw[s])
    return out


def cmd_build(a) -> int:
    recipe = Path(a.recipe_dir)
    data_root = Path(a.data_root)
    dl = Path(a.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_path = Path(a.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(a.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows_out = []
    day_stats = []
    tot = collections.Counter()
    for day in read_dates(recipe):
        k, rg, interior, cols = load_day(dl / day["date"], day["size"])
        slots = derive_slots_build(interior, cols)
        ds = collections.Counter(interior_slots=len(interior), absent=len(interior) - len(slots), rows=rg["num_rows"])
        for s in interior:
            if s not in slots:
                continue
            rows, raw = slots[s]
            vals = [r[1] for r in rows]
            if not all(ts_ok(r[0]) for r in rows):
                ds["skipped_bad_ts"] += 1
                continue
            if max(vals) >= U64:
                ds["skipped_ge_2_64"] += 1
                continue
            if len(vals) < MIN_BIDS:
                ds["skipped_thin"] += 1
                continue
            blob = struct.pack(f"<{len(vals)}Q", *vals)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/slot_{s}.bin"
            (data_root / rel).write_bytes(blob)
            ds["emitted"] += 1
            ds["raw_rows"] += raw
            ds["bids"] += len(vals)
            ds["zero_bids"] += vals.count(0)
            rows_out.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 64, "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": len(blob), "value_count": len(vals),
                "source_date": day["date"], "row_group": k, "slot": s, "raw_rows": raw,
                "distinct_bids": len(vals), "zero_bids": vals.count(0), "min": min(vals), "max": max(vals),
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
        tot.update(ds)
        day_stats.append({"date": day["date"], "row_group": k, **ds})
        print(f"{day['date']} rg={k} rows={rg['num_rows']} interior={len(interior)} emitted={ds['emitted']} "
              f"bids={ds['bids']} raw={ds['raw_rows']} absent={ds['absent']} thin={ds['skipped_thin']} "
              f"ge2^64={ds['skipped_ge_2_64']} bad_ts={ds['skipped_bad_ts']}", flush=True)
    with index_path.open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows_out)
    summary = {"dataset_id": DATASET_ID, "days": day_stats, "totals": dict(tot), "sample_count": len(rows_out),
               "total_size_bytes": total_bytes, "min_bids": MIN_BIDS}
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"build_summary samples={len(rows_out)} bytes={total_bytes} bids={tot['bids']} raw_rows={tot['raw_rows']} "
          f"zero_bids={tot['zero_bids']} absent={tot['absent']} thin={tot['skipped_thin']} ge2^64={tot['skipped_ge_2_64']} "
          f"bad_ts={tot['skipped_bad_ts']}")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows_out) or ser["total_size_bytes"] != total_bytes:
        print(f"WARNING: manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
              f"realized {len(rows_out)} / {total_bytes}", file=sys.stderr)
    return 0


# ------------------------------------------------------------------ verify --


def derive_slots_verify(interior, cols):
    """Independent path: per-slot lists, full sort, adjacent-duplicate removal."""
    lo, hi = interior[0], interior[-1]
    keep = set(interior)
    lists = collections.defaultdict(list)
    for i, s in enumerate(cols["slot"]):
        if lo <= s <= hi and s in keep:
            v = cols["value"][i]
            lists[s].append((cols["timestamp_ms"][i], int.from_bytes(v, "little"), cols["relay_name"][i], cols["builder_pubkey"][i]))
    out = {}
    for s, rows in lists.items():
        rows.sort()
        uniq = [rows[0]]
        for row in rows[1:]:
            if row != uniq[-1]:
                uniq.append(row)
        out[s] = (uniq, len(rows))
    return out


def cmd_verify(a) -> int:
    recipe = Path(a.recipe_dir)
    data_root = Path(a.data_root)
    dl = Path(a.downloads)
    rows = [json.loads(line) for line in Path(a.index).read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        die("duplicate sample_path in index")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != set(by_path):
        die(f"sample files and index differ: {len(on_disk ^ set(by_path))} paths")
    expected = {}
    skipped_over = skipped_thin = skipped_bad_ts = 0
    for day in read_dates(recipe):
        k, rg, interior, cols = load_day(dl / day["date"], day["size"])
        for s, (uniq, raw) in derive_slots_verify(interior, cols).items():
            vals = [u[1] for u in uniq]
            if uniq[0][0] < TS_MIN or uniq[-1][0] > TS_MAX:  # rows are sorted by timestamp_ms first
                skipped_bad_ts += 1
                continue
            if any(v >= U64 for v in vals):
                skipped_over += 1
                continue
            if len(vals) < MIN_BIDS:
                skipped_thin += 1
                continue
            expected[f"samples/{DATASET_ID}/{SERIES_ID}/slot_{s}.bin"] = (day["date"], k, s, raw, vals)
    if set(expected) != set(by_path):
        die(f"re-derived sample set differs from index: {len(set(expected) ^ set(by_path))} paths")
    counter = collections.Counter()
    total_vals = 0
    sizes = []
    for rel, (date, k, s, raw, vals) in sorted(expected.items()):
        r = by_path[rel]
        blob = (data_root / rel).read_bytes()
        if blob != struct.pack(f"<{len(vals)}Q", *vals):
            die(f"{rel}: bytes differ from the independent re-derivation")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 64,
                "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(blob),
                "value_count": len(vals), "source_date": date, "row_group": k, "slot": s, "raw_rows": raw,
                "min": min(vals), "max": max(vals), "zero_bids": vals.count(0),
                "sha256": hashlib.sha256(blob).hexdigest()}
        for key, v in want.items():
            if r.get(key) != v:
                die(f"{rel}: index field {key}={r.get(key)!r}, expected {v!r}")
        if len(set(vals)) < 2:
            die(f"{rel}: constant sample")
        counter.update(vals)
        total_vals += len(vals)
        sizes.append(len(vals))
    total_bytes = 8 * total_vals
    top_val, top_n = counter.most_common(1)[0]
    if top_n >= 0.8 * total_vals:
        die(f"degenerate series: value {top_val} fills {top_n}/{total_vals}")
    if len(counter) < 1000:
        die(f"degenerate series: only {len(counter)} distinct values")
    med = statistics.median(sizes)
    if total_vals < 10_000 or med < 1000:
        die(f"below floor: {total_vals} values, median {med}")
    if total_bytes > 1_000_000_000:
        die(f"primary output {total_bytes} B exceeds the 1 GB cap")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        die(f"manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
            f"realized {len(rows)} / {total_bytes}")
    st = json.loads(Path(a.stats).read_text())
    if (st["totals"].get("skipped_ge_2_64", 0) != skipped_over or st["totals"].get("skipped_thin", 0) != skipped_thin
            or st["totals"].get("skipped_bad_ts", 0) != skipped_bad_ts):
        die("skip counts in ingest_stats.json differ from the re-derivation")
    print(f"verify_summary=ok samples={len(rows)} values={total_vals} bytes={total_bytes} median_values={med} "
          f"distinct_values={len(counter)} top_value_share={top_n / total_vals:.4f} "
          f"skipped_ge_2^64={skipped_over} skipped_thin={skipped_thin} skipped_bad_timestamp={skipped_bad_ts}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer-len")
    p.add_argument("tail8")
    p.set_defaults(fn=cmd_footer_len)
    p = sub.add_parser("plan")
    p.add_argument("footer")
    p.add_argument("size", type=int)
    p.set_defaults(fn=cmd_plan)
    p = sub.add_parser("check")
    p.add_argument("date_dir")
    p.add_argument("size", type=int)
    p.set_defaults(fn=cmd_check)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        for opt in ("--recipe-dir", "--downloads", "--data-root", "--index", "--stats", "--manifest"):
            p.add_argument(opt, required=True)
        p.set_defaults(fn=fn)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
