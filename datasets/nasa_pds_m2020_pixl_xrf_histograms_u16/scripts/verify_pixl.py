#!/usr/bin/env python3
"""Independent verifier for nasa_pds_m2020_pixl_xrf_histograms_u16.

Does not import pixl.py. Re-reads the pinned downloads with a separate label
check (regular expressions instead of ElementTree) and a separate CSV decode
(bytes.split instead of csv/array), re-applies the same rejection policy
(whole product rejected on any channel value that is not an ASCII integer in
0..65535; constant rows and rows with < 100 total counts dropped), packs the expected little-endian uint16
bytes with struct, and byte-compares every sample, index row and manifest
total.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_m2020_pixl_xrf_histograms_u16"
SERIES_ID = "pixl_ena_pmc_xrf_histogram_u16"
N = 4096
# Dark / X-ray-tube-off readings (~20-45 counts in 60 s) carry no XRF spectrum.
MIN_TOTAL = 100
INDEX_REQUIRED = {
    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
    "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * N, "value_count": N,
}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def tag(text: str, name: str) -> list[str]:
    return [m.strip() for m in re.findall(rf"<{name}(?:\s[^>]*)?>([^<]*)</{name}>", text)]


def label_facts(xml: str, csv_name: str) -> tuple[int, int]:
    if tag(xml, "file_name") != [csv_name]:
        fail(f"{csv_name}: label file_name")
    tables = re.findall(r"<Table_Delimited>(.*?)</Table_Delimited>", xml, re.S)
    if len(tables) != 1:
        fail(f"{csv_name}: label table count")
    t = tables[0]
    if "HISTOGRAM NORMAL A" not in t.split("<Record_Delimited>")[0].upper():
        fail(f"{csv_name}: not a detector-A normal histogram table")
    names = [n.lower() for n in tag(t, "name")]
    dtypes = tag(t, "data_type")
    if "<Group_Field_Delimited>" in t:
        g = re.search(r"<Group_Field_Delimited>(.*?)</Group_Field_Delimited>", t, re.S).group(1)
        if tag(g, "repetitions") != [str(N)] or tag(g, "data_type") != ["ASCII_Integer"]:
            fail(f"{csv_name}: HISTOGRAM group")
    else:
        if names[-N:] != [f"channel_{i}" for i in range(1, N + 1)] or dtypes[-N:] != ["ASCII_Integer"] * N:
            fail(f"{csv_name}: channel fields")
    return int(tag(t, "offset")[0]), int(tag(t, "records")[0])


def decode(csv_bytes: bytes, offset: int, records: int, name: str):
    """-> (rows: list[list[int]] | None, pmcs, reason)."""
    lines = csv_bytes.split(b"\r\n")
    if lines[-1] != b"":
        fail(f"{name}: missing final CRLF")
    header = lines[0].split(b",")
    if len(lines[0]) + 2 != offset:
        fail(f"{name}: header offset")
    body = lines[1:-1]
    if len(body) != records:
        fail(f"{name}: {len(body)} rows vs label {records}")
    col = {h: i for i, h in enumerate(header)}
    chan = [col[f"channel_{i}".encode()] for i in range(1, N + 1)]
    pmc_col = col[b"PMC"]
    out, pmcs = [], []
    for k, line in enumerate(body):
        f = line.split(b",")
        if len(f) != len(header):
            fail(f"{name}: row {k} width")
        vals = []
        for i in chan:
            s = f[i]
            if not re.fullmatch(rb"[0-9]+", s):
                return None, None, f"row {k} non-integer {s!r}"
            v = int(s)
            if v > 65535:
                return None, None, f"row {k} overflow {v}"
            vals.append(v)
        out.append(vals)
        pmcs.append(int(f[pmc_col]))
    return out, pmcs, None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    root = Path(a.data_root).resolve()
    ddir = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    sources = list(csv.DictReader(open(recipe / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    index = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    summary = json.loads((root / "filtered" / DATASET_ID / "build_summary.json").read_text(encoding="utf-8"))

    expected_paths = []
    rejected, dropped = [], []
    pos = 0
    total_values = zero_values = 0
    gmax = 0
    distinct = set()
    for r in sources:
        cb = (ddir / r["csv_filename"]).read_bytes()
        xb = (ddir / r["xml_filename"]).read_bytes()
        if len(cb) != int(r["csv_bytes"]) or hashlib.md5(cb).hexdigest() != r["csv_md5"]:
            fail(f"{r['csv_filename']}: size/md5")
        if len(xb) != int(r["xml_bytes"]) or hashlib.md5(xb).hexdigest() != r["xml_md5"]:
            fail(f"{r['xml_filename']}: size/md5")
        offset, records = label_facts(xb.decode("utf-8"), r["csv_filename"])
        rows, pmcs, reason = decode(cb, offset, records, r["csv_filename"])
        if reason:
            rejected.append(r["csv_filename"])
            print(f"rejected product {r['csv_filename']}: {reason}")
            continue
        stem = r["csv_filename"][:-4]
        for k, (vals, pmc) in enumerate(zip(rows, pmcs)):
            if min(vals) == max(vals) or sum(vals) < MIN_TOTAL:
                dropped.append((r["csv_filename"], k))
                continue
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}/row{k:05d}_pmc{pmc:05d}.bin"
            if pos >= len(index):
                fail("index shorter than expected")
            row = index[pos]
            pos += 1
            for key, val in INDEX_REQUIRED.items():
                if row.get(key) != val:
                    fail(f"index {rel}: {key}={row.get(key)!r}")
            if row["sample_path"] != rel or row["source_product"] != r["csv_filename"] or row["pmc"] != pmc:
                fail(f"index order/path mismatch at {rel}: {row['sample_path']}")
            if row["min"] != min(vals) or row["max"] != max(vals):
                fail(f"index min/max {rel}")
            data = (root / rel).read_bytes()
            if data != struct.pack(f"<{N}H", *vals):
                fail(f"sample bytes differ: {rel}")
            expected_paths.append(rel)
            total_values += N
            zero_values += vals.count(0)
            gmax = max(gmax, max(vals))
            if len(distinct) < 100000:
                distinct.update(vals)
    if pos != len(index):
        fail(f"index has {len(index) - pos} extra rows")
    on_disk = sorted(p.relative_to(root).as_posix() for p in sdir.rglob("*") if p.is_file())
    if on_disk != sorted(expected_paths):
        fail(f"sample directory has {len(on_disk)} files, expected {len(expected_paths)}")
    if sorted(x["csv_filename"] for x in summary["rejected_products"]) != sorted(rejected):
        fail("rejected product set differs from build_summary.json")
    if sorted((x["csv_filename"], x["row"]) for x in summary["dropped_rows"]) != sorted(dropped):
        fail("dropped row set differs from build_summary.json")

    n = len(expected_paths)
    nbytes = n * 2 * N
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series entry")
    s = series[0]
    if s["sample_count"] != n or s["total_size_bytes"] != nbytes:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {n}/{nbytes}")
    used = len(sources) - len(rejected)
    if used < 25:
        fail(f"only {used} products usable")
    zero_frac = zero_values / total_values
    # Degeneracy: real XRF spectra use the upper byte, have many distinct
    # count levels, and are not dominated by zero beyond the physical ~50%.
    if gmax <= 255 or len(distinct) < 1000 or zero_frac > 0.8:
        fail(f"degenerate output max={gmax} distinct={len(distinct)} zero_fraction={zero_frac:.3f}")
    print(f"verified samples={n} bytes={nbytes} products_used={used} rejected_products={len(rejected)} "
          f"dropped_rows={len(dropped)} max={gmax} distinct>={len(distinct)} zero_fraction={zero_frac:.4f}")


if __name__ == "__main__":
    main()
