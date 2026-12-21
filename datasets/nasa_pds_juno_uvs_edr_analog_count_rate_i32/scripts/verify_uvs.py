#!/usr/bin/env python3
"""Independent verification of the Juno UVS analog count-rate samples.

Re-derives every sample from the local slices with a code path separate from
the build (own FITS card reader, column gathered by byte slicing and
int.from_bytes, struct.pack('<i') per value), re-applies the same withholding
policy, byte-compares each sample, re-checks index fields, stray files and
manifest totals, and rejects degenerate output.
"""
import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "nasa_pds_juno_uvs_edr_analog_count_rate_i32"
SERIES_ID = "juno_uvs_analog_count_rate_i32"
RECORD = 2880
CEILING = 655350
U16_MAX = 65535
MIN_VALUES = 1000
MIN_DISTINCT = 32
MAX_TOP_FRACTION = 0.5
MAX_WITHHELD_FRACTION = 0.10
MAX_FILL_ROW_FRACTION = 0.01


def fail(msg):
    sys.exit("VERIFY FATAL: " + msg)


def read_inventory(path):
    lines = open(path, encoding="ascii").read().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, line.split("\t"))) for line in lines[1:] if line.strip()]


def header_cards(record):
    cards = {}
    for i in range(0, RECORD, 80):
        card = record[i:i + 80].decode("ascii")
        if card.startswith("END "):
            return cards
        if card[8:10] == "= ":
            raw = card[10:].lstrip()
            if raw.startswith("'"):
                val = raw[1:].split("'", 1)[0].strip()
            else:
                val = raw.split("/", 1)[0].strip()
            cards[card[:8].strip()] = val
    fail("FITS header without END card")


def derive(row, path):
    rows = int(row["rows"])
    blob = open(path, "rb").read()
    if len(blob) != RECORD + 12 * rows:
        fail(f"{row['product']}: slice size {len(blob)}")
    cards = header_cards(blob[:RECORD])
    want = {"XTENSION": "BINTABLE", "NAXIS1": "12", "NAXIS2": str(rows), "TFIELDS": "2",
            "TTYPE2": "COUNT_RATE", "TFORM2": "J"}
    for k, v in want.items():
        if cards.get(k) != v:
            fail(f"{row['product']}: FITS card {k}={cards.get(k)!r} want {v!r}")
    if cards.get("TZERO2", "0") not in ("0", "0.0") or cards.get("TSCAL2", "1") not in ("1", "1.0"):
        fail(f"{row['product']}: COUNT_RATE is scaled/offset")
    table = blob[RECORD:]
    values = []
    fill = 0
    for i in range(0, len(table), 12):
        # IEEE-754 exponent all ones -> SCLK_TIME is NaN/Inf: a no-data row, dropped (same policy as the build)
        if (int.from_bytes(table[i:i + 2], "big") & 0x7FF0) == 0x7FF0:
            fill += 1
            continue
        values.append(int.from_bytes(table[i + 8:i + 12], "big", signed=True))
    if fill > MAX_FILL_ROW_FRACTION * rows:
        fail(f"{row['product']}: {fill} non-finite SCLK rows (> 1%)")
    return blob, values, fill


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--max-withheld-fraction", type=float, default=MAX_WITHHELD_FRACTION)
    a = ap.parse_args()
    root = a.data_root
    inv = read_inventory(os.path.join(a.recipe, "files.tsv"))
    manifest = tomllib.loads(open(os.path.join(a.recipe, "manifest.toml"), encoding="utf-8").read())
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(line) for line in open(idx_path, encoding="ascii") if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample paths in index")
    stats = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json"), encoding="ascii"))
    withheld_build = {w["product"] for w in stats["withheld"]}
    withheld = set()
    seen = set()
    total_values = total_bytes = 0
    for row in inv:
        product = row["product"]
        blob, vals, fill = derive(row, os.path.join(root, "downloads", DATASET_ID, "slices", product + ".analog.bin"))
        n = len(vals)
        lo, hi = min(vals), max(vals)
        if lo < 0 or hi > CEILING or hi <= U16_MAX:
            withheld.add(product)
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{product}.i32"
        if rel not in by_path:
            fail(f"{product}: missing from index")
        ir = by_path[rel]
        seen.add(rel)
        expected = b"".join(struct.pack("<i", v) for v in vals)
        actual = open(os.path.join(root, rel), "rb").read()
        if actual != expected:
            fail(f"{product}: sample bytes differ from independent derivation")
        c = collections.Counter(vals)
        top_value, top_count = max(c.items(), key=lambda kv: (kv[1], -kv[0]))
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * n, "value_count": n,
            "min": lo, "max": hi, "distinct_values": len(c),
            "above_u16_fraction": round(sum(v for k, v in c.items() if k > U16_MAX) / n, 6),
            "zero_fraction": round(c.get(0, 0) / n, 6),
            "top_value_fraction": round(top_count / n, 6),
            "saturated_655350_count": c.get(CEILING, 0),
            "off_lattice_count": sum(v for k, v in c.items() if k % 10),
            "perijove": int(row["perijove"]),
            "dropped_fill_rows": fill, "source_rows": int(row["rows"]),
            "slice_sha256": hashlib.sha256(blob).hexdigest(),
            "sample_sha256": hashlib.sha256(actual).hexdigest(),
        }
        for k, v in checks.items():
            if ir.get(k) != v:
                fail(f"{product}: index {k}={ir.get(k)!r} recomputed {v!r}")
        if n < MIN_VALUES:
            fail(f"{product}: only {n} values")
        if len(c) < MIN_DISTINCT:
            fail(f"{product}: only {len(c)} distinct values")
        if top_count / n > MAX_TOP_FRACTION:
            fail(f"{product}: value {top_value} covers {top_count / n:.1%} of rows")
        if lo == hi:
            fail(f"{product}: constant sample")
        total_values += n
        total_bytes += 4 * n
    if withheld != withheld_build:
        fail(f"withheld set {sorted(withheld)} != build {sorted(withheld_build)}")
    if len(withheld) > a.max_withheld_fraction * len(inv):
        fail(f"{len(withheld)} withheld products (> {a.max_withheld_fraction:.0%})")
    stray_index = set(by_path) - seen
    if stray_index:
        fail(f"index rows without derivation: {sorted(stray_index)[:3]}")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f}" for f in os.listdir(out_dir)}
    if on_disk != seen:
        fail(f"stray or missing sample files: {sorted(on_disk ^ seen)[:3]}")
    if set(os.listdir(os.path.join(root, "samples", DATASET_ID))) != {SERIES_ID}:
        fail("unexpected series directories")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one series")
    s = series[0]
    if s["sample_count"] != len(seen) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(seen)}/{total_bytes}")
    print(f"verify ok samples={len(seen)} withheld={len(withheld)} values={total_values} bytes={total_bytes}")


if __name__ == "__main__":
    main()
