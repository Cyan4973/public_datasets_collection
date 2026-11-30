#!/usr/bin/env python3
"""Independent verification of the GRAV-D full-field gravity samples.

Re-derives every expected segment from the local zips with a separate parser
(decimal.Decimal for gravity, datetime for timestamps) and byte-compares each
emitted sample; checks the index, manifest counts, value lattice, physical
range, non-constancy, 1 Hz cadence, and acceptance floors.  Pure stdlib.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import math
import struct
import sys
import tomllib
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "noaa_ngs_gravd_airborne_full_field_gravity_f64"
SERIES_ID = "gravd_full_field_gravity_f64"
MIN_EPOCHS = 1000
MIN_DISTINCT = 10  # a real >=1000-epoch line has far more distinct values
LO, HI = Decimal("960000.00"), Decimal("990000.00")
CENT = Decimal("0.01")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def t_seconds(tok: str) -> tuple[Decimal, bool]:
    if len(tok) == 17 and tok.isdigit():
        d = dt.datetime.strptime(tok[:14], "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)
        return Decimal(int(d.timestamp())) + Decimal(tok[14:]) / 1000, False
    return Decimal(tok), True


def grav(tok: str) -> Decimal | None:
    try:
        v = Decimal(tok)
    except InvalidOperation:
        return None
    if not v.is_finite() or v < LO or v > HI:
        return None
    if v != v.quantize(CENT):
        fail(f"gravity {tok!r} off the 0.01 mGal lattice")
    return v


def expected_segments(block: str, text_lines) -> list[tuple[str, int, list[Decimal]]]:
    out = []
    counts: dict[str, int] = {}
    run: list[Decimal] = []
    run_key = None
    last = None  # (line_id, t, sod)

    def flush():
        nonlocal run, run_key
        if run_key is not None and len(run) >= MIN_EPOCHS:
            out.append((run_key[0], run_key[1], run))
        run, run_key = [], None

    started = False
    for raw in text_lines:
        parts = raw.split()
        if not parts:
            continue
        if not (parts[0][:4] == block and len(parts[0]) > 4 and parts[0].isalnum()):
            if started:
                fail(f"{block}: unexpected row {raw[:60]!r}")
            continue
        started = True
        if len(parts) not in (6, 7):
            fail(f"{block}: row with {len(parts)} columns")
        lid = parts[0]
        t, sod = t_seconds(parts[1])
        g = grav(parts[5])
        contiguous = False
        if last is not None and last[0] == lid:
            step = t - last[1]
            if sod and last[2] and step < 0:
                wrapped = step + 86400
                if 0 < wrapped <= 1:
                    step = wrapped
            if 0 < step < 1:
                fail(f"{block}: sub-second cadence {step} s in line {lid}")
            contiguous = step == 1
        last = (lid, t, sod)
        if g is None:
            flush()
            continue
        if not contiguous or run_key is None:
            flush()
            k = counts.get(lid, 0)
            counts[lid] = k + 1
            run_key = (lid, k)
        run.append(g)
    flush()
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    with open(a.sources, newline="", encoding="utf-8") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample paths in index")

    expected_paths = []
    blocks_with_samples = set()
    nonconst = 0
    for s in sources:
        zp = Path(a.downloads) / "zips" / s["zip_name"]
        with zipfile.ZipFile(zp) as zf, zf.open(s["main_member"]) as fh:
            segs = expected_segments(s["block"], io.TextIOWrapper(fh, encoding="latin-1"))
        for lid, k, vals in segs:
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{s['block']}/{lid}_s{k:02d}.bin"
            expected_paths.append(rel)
            row = by_path.get(rel)
            if row is None:
                fail(f"expected sample missing from index: {rel}")
            data = (root / rel).read_bytes()
            want = struct.pack(f"<{len(vals)}d", *(float(v) for v in vals))
            if data != want:
                fail(f"byte mismatch in {rel}")
            got = struct.unpack(f"<{len(vals)}d", data)
            for x, v in zip(got, vals):
                if not math.isfinite(x) or Decimal(repr(x)).quantize(CENT) != v:
                    fail(f"round-trip mismatch in {rel}: {x!r} vs {v}")
            if (row["value_count"], row["sample_size_bytes"]) != (len(vals), len(data)):
                fail(f"index counts wrong for {rel}")
            if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("float", 64, "little", 8):
                fail(f"index dtype fields wrong for {rel}")
            if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
                fail(f"index ids wrong for {rel}")
            if row["min"] != min(got) or row["max"] != max(got):
                fail(f"index min/max wrong for {rel}")
            if min(got) == max(got):
                fail(f"constant sample {rel}")
            if len(set(got)) < MIN_DISTINCT:
                fail(f"degenerate sample (<{MIN_DISTINCT} distinct values) {rel}")
            nonconst += 1
            blocks_with_samples.add(s["block"])
        print(f"verified {s['block']}: segments={len(segs)}", flush=True)

    if [r["sample_path"] for r in index] != expected_paths:
        fail("index rows differ from the independently derived sample list/order")
    on_disk = sorted(str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected_paths):
        fail("sample directory contains unexpected or missing files")
    missing_blocks = [s["block"] for s in sources if s["block"] not in blocks_with_samples]
    if missing_blocks:
        fail(f"pinned blocks without any kept segment: {missing_blocks}")

    counts = sorted(r["value_count"] for r in index)
    total_values = sum(counts)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    median = counts[len(counts) // 2]
    if total_values < 10_000 and total_bytes < 100_000:
        fail("below aggregate floor")
    if median < 1000 or counts[0] < MIN_EPOCHS:
        fail(f"median/minimum sample size too small ({median}, {counts[0]})")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    ser = [x for x in man["series"] if x["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")
    print(f"verify ok: blocks={len(sources)} samples={len(index)} values={total_values} bytes={total_bytes} "
          f"median_values={median} min_values={counts[0]} max_values={counts[-1]}")


if __name__ == "__main__":
    main()
