#!/usr/bin/env python3
"""Independently re-derive every superframe sample from processed.csv and check it.

Usage: verify_samples.py <data_dir> [--csv PATH] [--dataset-id ID]
                         [--manifest PATH] [--min-kept N] [--expected-bytes N]

Decoding here uses binascii + array('h') (not struct) and csv.DictReader,
then applies the same row/superframe policy as build (scripts/common.py).
Each expected payload is compared by SHA-256 with the file on disk; index
fields, value statistics, the auxiliary table, degenerate-output rules and
manifest totals are recomputed.
"""

from __future__ import annotations

import argparse
import array
import binascii
import collections
import csv
import hashlib
import json
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402


def le_int16(raw: bytes) -> array.array:
    arr = array.array("h")
    arr.frombytes(raw)
    if sys.byteorder == "big":
        arr.byteswap()
    return arr


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("data_dir")
    parser.add_argument("--csv")
    parser.add_argument("--dataset-id", default=C.DATASET_ID)
    parser.add_argument("--manifest")
    parser.add_argument("--min-kept", type=int, default=C.MIN_KEPT_SUPERFRAMES)
    parser.add_argument("--expected-bytes", type=int, default=C.CSV_BYTES)
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    dsid = args.dataset_id
    csv_path = Path(args.csv) if args.csv else data_dir / "downloads" / dsid / C.CSV_NAME
    if args.expected_bytes and csv_path.stat().st_size != args.expected_bytes:
        fail(f"input size {csv_path.stat().st_size} != {args.expected_bytes}")

    C.raise_field_limit()
    rows = 0
    row_drops = 0
    phy_dev = 0
    groups: dict[int, dict[int, list]] = collections.defaultdict(dict)
    dup_sf: set[int] = set()
    with csv_path.open("r", encoding="ascii", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != C.EXPECTED_HEADER:
            fail(f"header changed: {reader.fieldnames}")
        for rec in reader:
            rows += 1
            if None in rec or any(v is None for v in rec.values()):
                row_drops += 1
                continue
            if any(rec[k].strip() != v for k, v in C.EXPECTED_PHY.items()):
                phy_dev += 1
                continue
            sf = C.superframe_id(rec["superframe"])
            anchor = C.anchor_id(rec["anchor"])
            rxpacc = C.rxpacc_value(rec["rxpacc"])
            fp = C.fp_index_milli(rec["fp_index"])
            if sf is None or anchor is None or rxpacc is None or fp is None:
                row_drops += 1
                continue
            text = rec["cir"].strip()
            if len(text) != C.CIR_HEX_CHARS:
                row_drops += 1
                continue
            try:
                raw = binascii.unhexlify(text)
            except (binascii.Error, ValueError):
                row_drops += 1
                continue
            vals = le_int16(raw)
            if len(vals) != C.CIR_VALUES:
                fail("decoded CIR length mismatch")
            if min(vals) == max(vals):
                row_drops += 1
                continue
            if anchor in groups[sf]:
                dup_sf.add(sf)
            groups[sf][anchor] = [rxpacc, fp, raw]
    if row_drops > C.MAX_ROW_DROP_FRACTION * rows:
        fail(f"row drops {row_drops}/{rows}")
    if phy_dev > C.MAX_PHY_DEVIATION_FRACTION * rows:
        fail(f"PHY deviations {phy_dev}/{rows}")

    expected: dict[int, tuple[bytes, list[int], list[tuple[int, int, int, int]]]] = {}
    single = 0
    for sf in sorted(groups):
        if sf in dup_sf:
            continue
        members = groups[sf]
        if len(members) < C.MIN_ANCHORS_PER_SUPERFRAME:
            single += 1
            continue
        order = sorted(members)
        expected[sf] = (
            b"".join(members[a][2] for a in order),
            order,
            [(sf, a, members[a][0], members[a][1]) for a in order],
        )
    total_sf = len(groups)
    if single > C.MAX_SINGLE_ANCHOR_SF_FRACTION * total_sf:
        fail(f"single-anchor superframes {single}/{total_sf}")
    if len(dup_sf) > C.MAX_DUP_ANCHOR_SF_FRACTION * total_sf:
        fail(f"duplicate-anchor superframes {len(dup_sf)}/{total_sf}")
    if len(expected) < args.min_kept:
        fail(f"only {len(expected)} superframes expected (< {args.min_kept})")

    index_path = data_dir / "index" / dsid / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    prim = [r for r in index if r["series_id"] == C.PRIMARY_SERIES]
    aux = [r for r in index if r["series_id"] == C.AUX_SERIES]
    if len(prim) + len(aux) != len(index) or len(aux) != 1:
        fail("index has unexpected series rows")
    if [r["superframe"] for r in prim] != sorted(expected):
        fail(f"indexed superframes differ from re-derived set ({len(prim)} vs {len(expected)})")

    sample_dir = data_dir / "samples" / dsid / C.PRIMARY_SERIES
    on_disk = {p.name for p in sample_dir.iterdir()}
    if on_disk != {Path(r["sample_path"]).name for r in prim}:
        fail("sample directory contents differ from index")

    hashes = set()
    counts = []
    aux_expected = []
    for r in prim:
        sf = r["superframe"]
        payload, order, aux_rows = expected[sf]
        path = data_dir / r["sample_path"]
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != hashlib.sha256(payload).hexdigest() or digest != r["sha256"]:
            fail(f"payload mismatch for superframe {sf}")
        if digest in hashes:
            fail(f"duplicate payload {sf}")
        hashes.add(digest)
        vals = le_int16(data)
        n = len(order)
        want = {
            "dataset_id": dsid, "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": len(vals),
            "anchor_count": n, "shape": [n, C.CIR_TAPS, 2],
            "anchors": [f"0x{a:04X}" for a in order],
            "sample_path": f"samples/{dsid}/{C.PRIMARY_SERIES}/sf{sf:07d}.bin",
        }
        for key, value in want.items():
            if r.get(key) != value:
                fail(f"index field {key} for superframe {sf}: {r.get(key)!r} != {value!r}")
        if len(vals) != n * C.CIR_VALUES:
            fail(f"value count for {sf}")
        hist = collections.Counter(vals)
        modal_value, modal_count = hist.most_common(1)[0]
        got = {"min": min(vals), "max": max(vals), "distinct_values": len(hist),
               "modal_value": modal_value, "modal_fraction": round(modal_count / len(vals), 6)}
        for key, value in got.items():
            if r.get(key) != value:
                fail(f"stat {key} for superframe {sf}: {r.get(key)!r} != {value!r}")
        if got["distinct_values"] < C.MIN_DISTINCT_PER_SAMPLE or got["modal_fraction"] > C.MAX_MODAL_FRACTION:
            fail(f"degenerate superframe {sf}: {got}")
        for k in range(n):
            seg = vals[k * C.CIR_VALUES:(k + 1) * C.CIR_VALUES]
            if min(seg) == max(seg):
                fail(f"constant CIR inside superframe {sf}")
        counts.append(len(vals))
        aux_expected.extend(aux_rows)

    counts.sort()
    mid = len(counts) // 2
    median = counts[mid] if len(counts) % 2 else (counts[mid - 1] + counts[mid]) / 2
    if median < C.MIN_MEDIAN_VALUES:
        fail(f"median {median} < {C.MIN_MEDIAN_VALUES}")

    a = aux[0]
    aux_path = data_dir / a["sample_path"]
    aux_arr = array.array("i")
    aux_arr.frombytes(aux_path.read_bytes())
    if sys.byteorder == "big":
        aux_arr.byteswap()
    flat = [v for rec in aux_expected for v in rec]
    if list(aux_arr) != flat:
        fail("auxiliary metadata table mismatch")
    if a["value_count"] != len(flat) or a["sample_size_bytes"] != 4 * len(flat) or a["bit_width"] != 32:
        fail("auxiliary index fields mismatch")

    if args.manifest:
        manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
        by_id = {s["id"]: s for s in manifest["series"]}
        for sid, rows_ in ((C.PRIMARY_SERIES, prim), (C.AUX_SERIES, aux)):
            s = by_id[sid]
            size = sum(r["sample_size_bytes"] for r in rows_)
            if s["sample_count"] != len(rows_) or s["total_size_bytes"] != size:
                fail(f"manifest totals for {sid}: {s['sample_count']}/{s['total_size_bytes']} vs {len(rows_)}/{size}")

    print(json.dumps({
        "verify": "ok", "rows": rows, "row_drops": row_drops, "phy_deviation": phy_dev,
        "superframes_total": total_sf, "single_anchor": single, "duplicate_anchor": len(dup_sf),
        "superframes_kept": len(prim), "cir_rows_kept": len(aux_expected),
        "primary_values": sum(counts), "median_values": median,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
