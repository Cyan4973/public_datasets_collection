#!/usr/bin/env python3
"""Independent verifier for jpl_gim_ionex_final_vtec_maps_i16.

Does NOT import the build parser. Re-derives each sample from the local gzip
IONEX file with a token/regex-based parse of the TEC MAP blocks, applies the
same missing-value policy (files containing any 9999 TEC entry are excluded),
and checks byte-exact equality with the emitted samples, index fields,
manifest totals, and non-degeneracy.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "jpl_gim_ionex_final_vtec_maps_i16"
SERIES_ID = "jpl_gim_vtec_0p1tecu_i16"
SHAPE = (13, 71, 73)
N = SHAPE[0] * SHAPE[1] * SHAPE[2]
TEC_BLOCK = re.compile(r"^\s*(\d+)\s+START OF TEC MAP\s*$(.*?)^\s*(\d+)\s+END OF TEC MAP\s*$",
                       re.M | re.S)


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def header_value(text: str, label: str) -> str:
    vals = [ln[:60].strip() for ln in text.splitlines() if ln[60:].strip() == label]
    if len(vals) != 1:
        fail(f"header label {label!r} occurs {len(vals)} times")
    return " ".join(vals[0].split())


def rederive(path: Path) -> tuple[list[int], int]:
    text = gzip.decompress(path.read_bytes()).decode("ascii").replace("\r\n", "\n")
    head, sep, body = text.partition("END OF HEADER")
    if not sep:
        fail(f"{path.name}: no END OF HEADER")
    checks = {
        "IONEX VERSION / TYPE": "1.0 IONOSPHERE MAPS GPS",
        "EXPONENT": "-1",
        "LAT1 / LAT2 / DLAT": "87.5 -87.5 -2.5",
        "LON1 / LON2 / DLON": "-180.0 180.0 5.0",
        "HGT1 / HGT2 / DHGT": "450.0 450.0 0.0",
        "# OF MAPS IN FILE": "13",
        "MAPPING FUNCTION": "NONE",
    }
    for lab, want in checks.items():
        got = header_value(head, lab)
        if got != want:
            fail(f"{path.name}: {lab} = {got!r}, expected {want!r}")
    if not header_value(head, "PGM / RUN BY / DATE").startswith("GIM V3.0 JPL - GNISD"):
        fail(f"{path.name}: program line is not GIM V3.0 JPL - GNISD")
    blocks = TEC_BLOCK.findall(body)
    if [int(a) for a, _, _ in blocks] != list(range(1, 14)) or any(a != b for a, _, b in blocks):
        fail(f"{path.name}: TEC MAP block numbering {[(a, b) for a, _, b in blocks]}")
    if body.count("START OF RMS MAP") != 13:
        fail(f"{path.name}: expected 13 RMS maps")
    values: list[int] = []
    for _, content, _ in blocks:
        lats = []
        for ln in content.splitlines():
            # full data lines are 80 columns wide (16 x I5), so classify by
            # letters rather than by columns 61-80
            if re.search(r"[A-Za-z]", ln):  # labelled record
                lab = ln[60:].strip()
                if lab == "LAT/LON1/LON2/DLON/H":
                    lats.append(float(ln[2:8]))
                elif lab != "EPOCH OF CURRENT MAP":
                    fail(f"{path.name}: unexpected record inside TEC MAP: {ln!r}")
                continue
            values.extend(int(tok) for tok in ln.split())
        if lats != [87.5 - 2.5 * i for i in range(71)]:
            fail(f"{path.name}: latitude rows malformed")
    if len(values) != N:
        fail(f"{path.name}: {len(values)} TEC values, expected {N}")
    return values, sum(1 for v in values if v == 9999)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = Path(a.repo_root) / a.data_dir
    dl = root / "downloads" / DATASET_ID / "ionex"
    manifest = tomllib.loads(Path(a.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ser = series[0]
    if (ser["role"], ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != \
            ("primary", "int", 16, "little"):
        fail("manifest series typing mismatch")

    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    by_src = {r["source_file"]: r for r in index}
    if len(by_src) != len(index):
        fail("duplicate source_file in index")

    sources = []
    with open(a.sources, encoding="ascii") as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                sources.append(dict(zip(cols, line.rstrip("\n").split("\t"))))

    expected_files = set()
    excluded = 0
    total_bytes = 0
    total_values = 0
    gmin, gmax = 1 << 30, -(1 << 30)
    years: dict[int, int] = {}
    prev_last_map = None
    seam_diffs = []
    for src in sources:
        p = dl / src["filename"]
        if not p.is_file() or p.stat().st_size != int(src["size_bytes"]):
            fail(f"missing or resized source {src['filename']}")
        values, nov = rederive(p)
        if nov:
            excluded += 1
            if src["filename"] in by_src:
                fail(f"{src['filename']} has 9999 entries but was emitted")
            prev_last_map = None
            continue
        expected_files.add(src["filename"])
        row = by_src.get(src["filename"])
        if row is None:
            fail(f"{src['filename']} missing from index")
        want = array("h", values)
        if sys.byteorder != "little":
            want.byteswap()
        want_bytes = want.tobytes()
        sample = root / row["sample_path"]
        got = sample.read_bytes()
        if got != want_bytes:
            fail(f"{row['sample_path']}: bytes differ from re-derived TEC values")
        stored = struct.unpack(f"<{N}h", got)
        lo, hi = min(stored), max(stored)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": 2 * N, "value_count": N, "min": lo, "max": hi,
            "sha256": hashlib.sha256(got).hexdigest(),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{row['sample_path']}: index {k}={row.get(k)!r} expected {v!r}")
        if not row["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            fail(f"bad sample_path {row['sample_path']}")
        if lo < 0:
            fail(f"{row['sample_path']}: negative VTEC {lo}")
        if hi - lo < 50 or len(set(stored)) < 100:
            fail(f"{row['sample_path']}: degenerate (range {lo}..{hi}, {len(set(stored))} distinct)")
        maps = [stored[k * 71 * 73:(k + 1) * 71 * 73] for k in range(13)]
        if any(maps[k] == maps[k + 1] for k in range(12)):
            fail(f"{row['sample_path']}: consecutive identical maps")
        if prev_last_map is not None:
            seam_diffs.append(sum(abs(x - y) for x, y in zip(prev_last_map, maps[0])) / len(maps[0]))
        prev_last_map = maps[12]
        gmin, gmax = min(gmin, lo), max(gmax, hi)
        total_bytes += len(got)
        total_values += N
        years[row["year"]] = years.get(row["year"], 0) + 1

    if set(by_src) != expected_files:
        fail(f"index has unexpected entries: {sorted(set(by_src) - expected_files)[:5]}")
    on_disk = sorted((root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if len(on_disk) != len(index):
        fail(f"{len(on_disk)} files on disk vs {len(index)} index rows")
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")
    if total_values < 10_000 or len(index) < 20:
        fail("below floor")
    seam = sorted(seam_diffs)
    seam_med = seam[len(seam) // 2] if seam else float("nan")
    print(f"verify=ok samples={len(index)} excluded_no_value={excluded} values={total_values} "
          f"bytes={total_bytes} min={gmin} max={gmax} per_year={dict(sorted(years.items()))}")
    print(f"day_seam_mean_abs_diff_map13_vs_next_map1_median={seam_med:.2f} (0.1 TECU; not de-duplicated)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
