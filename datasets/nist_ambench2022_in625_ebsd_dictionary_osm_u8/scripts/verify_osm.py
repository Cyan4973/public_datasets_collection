#!/usr/bin/env python3
"""Independently re-derive and check the AM Bench 2022 IN625 EBSD OSM uint8 samples.

Does not import the build script. For every pinned section it re-checks the
local .ctf size and sha256, re-reads the whole file as text with its own
parser (column positions looked up by name from the column line), checks the
header banner ('BC=OSM'), grid (750 x 750, 1.0 um step) and the 750 x 750
row-major scan order (EMsoft 5.0 labels row 0 as (0, 0) and row k >= 1 as
((k - 1) % 750 + 1, (k - 1) // 750); that exact label sequence is required),
re-derives each BC value with int() (requiring 0..255 and a canonical decimal
spelling) and byte-compares the derived raster with the sample file.

It then checks the sample index fields (paths, sizes, min/max, distinct
count, top value share, masked share, sha256), rejects constant or degenerate
samples (fewer than 16 distinct values, or one value covering 80% or more of
the pixels), rejects byte-identical samples, reports the masked (Error = -3)
pixel share per section, and checks the manifest totals. Missing-value policy
is the build's: nothing is dropped or substituted; masked pixels are kept.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "nist_ambench2022_in625_ebsd_dictionary_osm_u8"
SERIES_ID = "ebsd_osm_u8"
EXPECTED_SECTIONS = 51
EXPECTED_LIST = list(range(96, 597, 10))
GRID = 750
NPIX = GRID * GRID
FIXED = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
         "endianness": "little", "element_size_bytes": 1}
MIN_DISTINCT = 16
MAX_TOP_SHARE = 0.8


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def derive(path: Path) -> tuple[bytes, Counter]:
    text = path.read_bytes().decode("ascii")
    if not text.startswith("Channel Text File\r\n"):
        fail(f"{path.name}: not a Channel Text File")
    lines = text.split("\r\n")
    if lines[-1] != "":
        fail(f"{path.name}: file does not end with CRLF")
    lines.pop()
    if "BC=OSM" not in lines[1] or not lines[1].startswith("EMsoft v. 5_0_20220217_"):
        fail(f"{path.name}: banner {lines[1]!r} does not declare the EMsoft 5.0 BC=OSM export")
    start = next((i for i, l in enumerate(lines[:64]) if l.startswith("Phase\tX\tY\t")), None)
    if start is None:
        fail(f"{path.name}: no column line")
    names = lines[start].split("\t")
    hdr = {l.split("\t")[0]: l.split("\t")[1].strip() for l in lines[1:start] if "\t" in l}
    if hdr.get("XCells") != str(GRID) or hdr.get("YCells") != str(GRID):
        fail(f"{path.name}: header grid {hdr.get('XCells')}x{hdr.get('YCells')}")
    if float(hdr.get("XStep", "nan")) != 1.0 or float(hdr.get("YStep", "nan")) != 1.0:
        fail(f"{path.name}: header step {hdr.get('XStep')}/{hdr.get('YStep')}")
    rows = lines[start + 1:]
    if len(rows) != NPIX:
        fail(f"{path.name}: {len(rows)} data rows != {NPIX}")
    ix, iy, ie, ib = names.index("X"), names.index("Y"), names.index("Error"), names.index("BC")
    width = len(names)
    if width != 11:
        fail(f"{path.name}: column line has {width} names")
    out = bytearray(NPIX)
    errors: Counter = Counter()
    for k, row in enumerate(rows):
        f = row.split("\t")
        if len(f) != width:
            fail(f"{path.name}: data row {k} has {len(f)} fields")
        if k == 0:
            gx, gy = 0, 0
        else:
            gy, gx = divmod(k - 1, GRID)
            gx += 1
        if float(f[ix]) != gx or float(f[iy]) != gy:
            fail(f"{path.name}: data row {k} at ({f[ix]}, {f[iy]}), expected ({gx}, {gy})")
        tok = f[ib]
        v = int(tok)
        if str(v) != tok or not (0 <= v <= 255):
            fail(f"{path.name}: data row {k} BC={tok!r} is not a canonical integer in 0..255")
        out[k] = v
        errors[f[ie]] += 1
    return bytes(out), errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--sections", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    root: Path = args.data_root
    downloads = root / "downloads" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"

    specs = []
    for line in args.sections.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            s, size, sha = line.split("\t")
            specs.append((int(s), int(size), sha))
    if len(specs) != EXPECTED_SECTIONS or len({s for s, _, _ in specs}) != EXPECTED_SECTIONS:
        fail(f"expected {EXPECTED_SECTIONS} distinct pinned sections, got {len(specs)}")
    if [s for s, _, _ in specs] != EXPECTED_LIST:
        fail("pinned sections are not 96, 106, ..., 596")

    if not index_path.is_file():
        fail(f"missing index {index_path}")
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_section = {}
    for r in rows:
        if r.get("section") in by_section:
            fail(f"duplicate index row for section {r.get('section')}")
        by_section[r.get("section")] = r
    if len(rows) != len(specs):
        fail(f"index has {len(rows)} rows, expected {len(specs)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"section_{s:03d}.bin" for s, _, _ in specs):
        fail(f"sample directory holds unexpected files: {on_disk[:5]}...")

    total_bytes = 0
    masked_all = []
    hashes = set()
    global_hist: Counter = Counter()
    for section, size, sha in specs:
        name = f"LEROY_0113_EBSD_1_Section_{section}_DI_REFINED_masked.ctf"
        src = downloads / name
        if not src.is_file() or src.stat().st_size != size:
            fail(f"{src}: missing or wrong size")
        if sha256_file(src) != sha:
            fail(f"{name}: sha256 mismatch with pinned {sha}")
        derived, errors = derive(src)
        row = by_section.get(section)
        if row is None:
            fail(f"no index row for section {section}")
        for k, v in FIXED.items():
            if row.get(k) != v:
                fail(f"section {section}: index {k}={row.get(k)!r} != {v!r}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/section_{section:03d}.bin"
        if row.get("sample_path") != rel:
            fail(f"section {section}: sample_path {row.get('sample_path')!r} != {rel!r}")
        data = (root / rel).read_bytes()
        if len(data) != NPIX or row.get("sample_size_bytes") != NPIX or row.get("value_count") != NPIX:
            fail(f"section {section}: size fields {row.get('sample_size_bytes')}/{row.get('value_count')} vs {len(data)}")
        if data != derived:
            first = next(i for i in range(NPIX) if data[i] != derived[i])
            fail(f"section {section}: sample differs from re-derived OSM at pixel {first}")
        digest = hashlib.sha256(data).hexdigest()
        if row.get("sha256") != digest:
            fail(f"section {section}: sha256 mismatch")
        if digest in hashes:
            fail(f"section {section}: byte-identical to another section")
        hashes.add(digest)
        counts = Counter(data)
        global_hist.update(counts)
        top_value, top_n = counts.most_common(1)[0]
        top = top_n / NPIX
        vmin, vmax, distinct = min(counts), max(counts), len(counts)
        if distinct < MIN_DISTINCT or vmax <= vmin:
            fail(f"section {section}: only {distinct} distinct values (degenerate)")
        if top >= MAX_TOP_SHARE:
            fail(f"section {section}: value {top_value} covers {top:.3f} of the pixels")
        if (row.get("min"), row.get("max"), row.get("distinct_values"), row.get("top_value")) != (vmin, vmax, distinct, top_value):
            fail(f"section {section}: index min/max/distinct/top {row.get('min')}/{row.get('max')}/"
                 f"{row.get('distinct_values')}/{row.get('top_value')} != {vmin}/{vmax}/{distinct}/{top_value}")
        if abs(row.get("top_share", -1) - top) > 1e-6:
            fail(f"section {section}: index top_share disagrees")
        masked = errors.get("-3", 0) / NPIX
        if abs(row.get("masked_error_minus3_fraction", -1) - masked) > 1e-6:
            fail(f"section {section}: index masked fraction disagrees")
        masked_all.append(masked)
        total_bytes += len(data)
        print(f"section={section} error_codes={dict(sorted(errors.items()))} masked={masked:.4f} "
              f"osm={vmin}..{vmax} distinct={distinct} top={top_value}@{top:.4f}", flush=True)

    overall_top = global_hist.most_common(1)[0]
    print(f"overall_distinct={len(global_hist)} overall_top={overall_top[0]}@{overall_top[1] / (NPIX * len(specs)):.4f}")
    agg = hashlib.sha256()
    for s, _, _ in specs:
        agg.update((root / f"samples/{DATASET_ID}/{SERIES_ID}/section_{s:03d}.bin").read_bytes())
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    s = mseries.get(SERIES_ID)
    if s is None:
        fail(f"manifest lacks series {SERIES_ID}")
    if s.get("sample_count") != len(specs) or s.get("total_size_bytes") != total_bytes:
        fail(f"manifest {SERIES_ID}: {s.get('sample_count')}/{s.get('total_size_bytes')} != realized {len(specs)}/{total_bytes}")
    print(f"series={SERIES_ID} samples={len(specs)} bytes={total_bytes}")
    print(f"masked_fraction_min={min(masked_all):.4f} masked_fraction_max={max(masked_all):.4f} "
          f"masked_fraction_mean={sum(masked_all) / len(masked_all):.4f}")
    print(f"aggregate_sha256={agg.hexdigest()}")
    print("verify_status=ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
