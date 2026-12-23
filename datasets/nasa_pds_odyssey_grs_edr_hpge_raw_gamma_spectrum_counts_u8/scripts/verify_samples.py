#!/usr/bin/env python3
"""Independent verification of the Odyssey GRS EDR raw gamma spectrum samples.

Re-derives every sample from the downloaded row windows by plain byte slicing
(no struct, no shared code with grs_edr.py): for each 33,075-byte row the
BAD_CODE (bytes 273..276), FIRST_CHAN (281..282) and LAST_CHAN (283..284)
fields are read with int.from_bytes, rows with BAD_CODE != 0 or a channel
range other than 0..16383 are skipped (the build's policy), and for kept rows
the RAW_SPECTRUM high bytes (offsets 307, 309, ...) of channels 0..16382 must
all be zero while the low bytes (308, 310, ...) are the expected sample bytes.
Also checks the index fields, days.jsonl, manifest totals, and rejects
degenerate samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_odyssey_grs_edr_hpge_raw_gamma_spectrum_counts_u8"
SERIES_ID = "raw_spectrum_counts_u8"
ROW = 33075
SPEC = 307
KEEP = 16383
FIELDS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
          "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    dl = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idx = root / "index" / DATASET_ID / "samples.jsonl"
    days_idx = root / "index" / DATASET_ID / "days.jsonl"

    lines = Path(a.sources).read_text().splitlines()
    hdr = lines[0].split("\t")
    sources = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:] if ln.strip()]

    expected: dict[str, bytes] = {}
    expected_meta: dict[str, tuple[str, int, int]] = {}
    days_expected = {}
    for s in sources:
        day, start, n = s["day"], int(s["start_row"]), int(s["window_rows"])
        win = dl / s["year"] / day / f"gamma_spectra_{day}.rows_{start:06d}_{n:04d}.bin"
        data = win.read_bytes()
        if len(data) != n * ROW:
            fail(f"{win.name}: {len(data)} bytes, expected {n * ROW}")
        kept = 0
        for r in range(n):
            row = data[r * ROW:(r + 1) * ROW]
            bad = int.from_bytes(row[273:277], "big")
            fc = int.from_bytes(row[281:283], "big")
            lc = int.from_bytes(row[283:285], "big")
            if bad != 0 or fc != 0 or lc != 16383:
                continue
            spec = row[SPEC:SPEC + 2 * KEEP]
            if any(spec[0::2]):
                fail(f"{day} row {start + r}: a kept channel exceeds 255 (non-zero high byte)")
            name = f"{day}_row{start + r:05d}.u8"
            expected[name] = spec[1::2]
            expected_meta[name] = (day, start + r, int.from_bytes(row[SPEC + 2 * KEEP:SPEC + 2 * KEEP + 2], "big"))
            kept += 1
        days_expected[day] = (start, n, kept)

    rows = [json.loads(ln) for ln in idx.read_text().splitlines() if ln.strip()]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} rows, re-derivation expects {len(expected)}")
    files = sorted(p.name for p in sdir.iterdir())
    if files != sorted(expected):
        fail(f"sample directory holds {len(files)} files, expected {len(expected)} (names differ)")

    total = 0
    agg_low = agg_high = 0
    for r in rows:
        for k in FIELDS:
            if k not in r:
                fail(f"index row missing {k}")
        name = Path(r["sample_path"]).name
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}":
            fail(f"bad sample_path {r['sample_path']}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"{name}: wrong dtype fields")
        if name not in expected:
            fail(f"{name}: not re-derivable")
        exp = expected[name]
        got = (root / r["sample_path"]).read_bytes()
        if got != exp:
            fail(f"{name}: bytes differ from re-derivation")
        if r["sample_size_bytes"] != KEEP or r["value_count"] != KEEP or len(got) != KEEP:
            fail(f"{name}: size fields wrong")
        day, row_no, ovf = expected_meta[name]
        if (r["day"], r["row"], r["overflow_ch16383"]) != (day, row_no, ovf):
            fail(f"{name}: day/row/overflow metadata wrong")
        if r["sha256"] != hashlib.sha256(got).hexdigest():
            fail(f"{name}: sha256 mismatch")
        if (r["min"], r["max"], r["sum"]) != (min(got), max(got), sum(got)):
            fail(f"{name}: min/max/sum mismatch")
        # degeneracy checks
        distinct = len(set(got))
        zeros = got.count(0)
        if distinct < 4:
            fail(f"{name}: only {distinct} distinct values")
        if zeros / KEEP > 0.97:
            fail(f"{name}: {zeros / KEEP:.4f} zeros (near-empty spectrum)")
        low = sum(got[:2048])
        if low == 0:
            fail(f"{name}: no counts in channels 0-2047")
        agg_low += sum(got[:4096])
        agg_high += sum(got[12288:])
        total += len(got)
    if agg_low <= 3 * agg_high:
        fail(f"expected a falling channel-density gradient: ch0-4095={agg_low} ch12288-16382={agg_high}")

    drows = [json.loads(ln) for ln in days_idx.read_text().splitlines() if ln.strip()]
    if len(drows) != len(sources):
        fail("days.jsonl row count differs from sources.tsv")
    for d in drows:
        if days_expected.get(d["day"]) != (d["start_row"], d["window_rows"], d["kept"]):
            fail(f"days.jsonl entry for {d['day']} differs from re-derivation")
        if d["kept"] + sum(d["dropped"].values()) != d["window_rows"]:
            fail(f"days.jsonl {d['day']}: kept + dropped != window rows")

    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != total:
        fail(f"manifest totals {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} != realized {len(rows)}/{total}")
    print(f"verify ok samples={len(rows)} days={len(drows)} total_bytes={total} "
          f"ch0-4095={agg_low} ch12288-16382={agg_high}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
