#!/usr/bin/env python3
"""Independently re-derive and check the Bicing uint8 availability samples.

Independence from build: the 7z members are decoded with the pure-stdlib
reader in sevenz.py (Python lzma, raw LZMA2, member CRC32 and size checked)
instead of bsdtar/libarchive, and rows are split by hand instead of with the
csv module. The same missing-value policy is applied: rows whose station_id,
mechanical count, e-bike count or last_updated is blank or "NA" are dropped;
rows with a negative mechanical or e-bike count are dropped (counted); any other non-integer or >255 value is fatal; station-months with fewer than
288 rows, or with both series constant, are not emitted.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sevenz  # noqa: E402

DATASET_ID = "opendata_bcn_bicing_station_bikes_available_u8"
HEADER_LINE = ('"station_id","num_bikes_available","num_bikes_available_types.mechanical",'
               '"num_bikes_available_types.ebike","num_docks_available","last_reported",'
               '"is_charging_station","status","is_installed","is_renting","is_returning",'
               '"traffic","last_updated","ttl","V1"')
SERIES = {"mechanical_bikes_available_u8": 0, "ebikes_available_u8": 1}
MIN_ROWS = 288
MISSING = {"", "NA"}
FILL_WARN = 0.80


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def derive_month(path: Path, src: dict) -> dict:
    info = sevenz.parse_archive(path)
    if info["member_name"] != src["member_name"] or f"{info['crc32']:08x}" != src["member_crc32"]:
        fail(f"{path.name}: archive header does not match sources.tsv")
    lines = sevenz.iter_lines(path, info)
    if next(lines) != HEADER_LINE:
        fail(f"{path.name}: header changed")
    per_station: dict[int, list] = {}
    dropped = 0
    negative = 0
    for line in lines:
        f = line.split(",")
        if len(f) != 15:
            fail(f"{path.name}: unexpected field count {len(f)} in {line!r}")
        sid, mech, ebike, lu = f[0], f[2], f[3], f[12]
        if sid in MISSING or mech in MISSING or ebike in MISSING or lu in MISSING:
            dropped += 1
            continue
        try:
            sid_i, m, e, t = int(sid), int(mech), int(ebike), int(lu)
        except ValueError:
            fail(f"{path.name}: non-integer value in {line!r}")
        if m < 0 or e < 0:
            negative += 1
            continue
        if not (0 <= m <= 255 and 0 <= e <= 255):
            fail(f"{path.name}: value outside uint8 in {line!r}")
        per_station.setdefault(sid_i, []).append((t, m, e))
    out = {}
    for sid_i, recs in per_station.items():
        if len(recs) < MIN_ROWS:
            continue
        recs.sort(key=lambda r: r[0])  # stable: ties keep published order
        mech_b = bytes(r[1] for r in recs)
        ebike_b = bytes(r[2] for r in recs)
        if len(set(mech_b)) == 1 and len(set(ebike_b)) == 1:
            continue
        out[sid_i] = (hashlib.sha256(mech_b).hexdigest(), hashlib.sha256(ebike_b).hexdigest(), len(recs))
    return {"stations": out, "dropped_missing_rows": dropped, "dropped_negative_count_rows": negative}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()
    root = args.data_root
    manifest = tomllib.loads((args.recipe / "manifest.toml").read_text())
    with (args.recipe / "sources.tsv").open() as fh:
        header = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(header, line.rstrip("\n").split("\t"))) for line in fh if line.strip()]
    if len(sources) != 12:
        fail("sources.tsv must list 12 months")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text().splitlines() if x.strip()]
    by_key = {}
    for r in rows:
        if r["dataset_id"] != DATASET_ID or r["series_id"] not in SERIES:
            fail(f"bad index row {r}")
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != ("uint", 8, "little", 1):
            fail(f"bad dtype fields {r}")
        key = (r["series_id"], r["month"], r["station_id"])
        if key in by_key:
            fail(f"duplicate index key {key}")
        by_key[key] = r
        p = root / r["sample_path"]
        data = p.read_bytes()
        if len(data) != r["sample_size_bytes"] or len(data) != r["value_count"]:
            fail(f"size mismatch {p}")
        if hashlib.sha256(data).hexdigest() != r["sha256"]:
            fail(f"sha256 mismatch {p}")
        if min(data) != r["min"] or max(data) != r["max"]:
            fail(f"min/max mismatch {p}")

    # No unindexed sample files.
    for sid in SERIES:
        on_disk = {f"samples/{DATASET_ID}/{sid}/{p.name}" for p in (root / "samples" / DATASET_ID / sid).glob("*")}
        indexed = {r["sample_path"] for r in rows if r["series_id"] == sid}
        if on_disk != indexed:
            fail(f"{sid}: files on disk differ from index ({len(on_disk ^ indexed)} differences)")

    # Independent re-derivation from the archives.
    derived_keys = set()
    for src in sources:
        month = src["month"]
        path = root / "downloads" / DATASET_ID / src["filename"]
        if path.stat().st_size != int(src["size_bytes"]):
            fail(f"{path} has the wrong size")
        d = derive_month(path, src)
        for sid_i, (h_mech, h_ebike, n) in d["stations"].items():
            for series_id, h in (("mechanical_bikes_available_u8", h_mech), ("ebikes_available_u8", h_ebike)):
                key = (series_id, month, sid_i)
                r = by_key.get(key)
                if r is None:
                    fail(f"re-derived sample missing from index: {key}")
                if r["sha256"] != h or r["value_count"] != n:
                    fail(f"re-derived sample differs: {key}")
                derived_keys.add(key)
        print(json.dumps({"month": month, "station_months": len(d["stations"]),
                          "dropped_missing_rows": d["dropped_missing_rows"],
                          "dropped_negative_count_rows": d["dropped_negative_count_rows"]}), flush=True)
    if derived_keys != set(by_key):
        fail(f"index has {len(set(by_key) - derived_keys)} samples not re-derived")

    # Series-level checks against the manifest.
    mseries = {s["id"]: s for s in manifest["series"]}
    for series_id in SERIES:
        srows = [r for r in rows if r["series_id"] == series_id]
        counts = sorted(r["value_count"] for r in srows)
        total = sum(counts)
        median = counts[len(counts) // 2]
        hist = collections.Counter()
        for r in srows:
            hist.update((root / r["sample_path"]).read_bytes())
        top_val, top_n = hist.most_common(1)[0]
        ms = mseries[series_id]
        if ms["sample_count"] != len(srows) or ms["total_size_bytes"] != total:
            fail(f"{series_id}: manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                 f"!= realized {len(srows)}/{total}")
        if len(hist) < 10:
            fail(f"{series_id}: degenerate value set {sorted(hist)}")
        if median < 1000:
            fail(f"{series_id}: median sample length {median} < 1000")
        months = {r["month"] for r in srows}
        if len(months) != 12:
            fail(f"{series_id}: only {len(months)} months realized")
        frac = top_n / total
        print(json.dumps({"series": series_id, "samples": len(srows), "values": total,
                          "median_values": median, "distinct_values": len(hist),
                          "max_value": max(hist), "mode": top_val, "mode_fraction": round(frac, 4),
                          "fill_warning": frac >= FILL_WARN}))
    print("VERIFY OK")


if __name__ == "__main__":
    main()
