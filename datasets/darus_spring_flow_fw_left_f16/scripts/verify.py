#!/usr/bin/env python3
"""Independent verification of darus_spring_flow_fw_left_f16.

* re-derives the 25-scene selection from the downloaded central directory
  (sha256-pinned) and requires it to equal sources.tsv;
* re-checks every member (size, CRC-32, sha256 vs sidecar), re-decodes it and
  requires byte identity with the emitted sample;
* recomputes every statistic from the sample bytes with the independent
  bit-level binary16 decoder (flowstats.half_bits_to_float) and compares with
  the index;
* re-applies the missing-value / degeneracy policy (own implementation) and
  requires the realized drop set to equal build_stats.json;
* chunk-placement check independent of the HDF5 reader: across all samples,
  the mean |difference| between neighbouring values that straddle a
  135 x 240 chunk seam must stay within 5x of neighbours inside chunks
  (mis-placed chunks produce seams orders of magnitude larger);
* checks index fields, sample sizes, duplicates, stray files, constant
  samples, repository floors, the 1 GB cap and manifest scope.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import subprocess
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flowstats  # noqa: E402
import spring_h5  # noqa: E402

DATASET_ID = "darus_spring_flow_fw_left_f16"
SERIES_ID = "flow_fw_left_f16"
H, W, C = 2160, 3840, 2
VALUES = H * W * C
CD_SHA256 = "34b766317004eb081f56a65f5c08cb37df2482e39697a89bfecd723f1238f35c"
CHUNK_H, CHUNK_W = 135, 240
MAX_SEAM_RATIO = 5.0
INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "float_format")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def own_policy(st: dict) -> tuple[bool, bool]:
    """(fatal, drop) re-implemented from the manifest's missing_value_policy text."""
    fatal = (st["nan_value_count"] + st["inf_value_count"]) > 0.05 * VALUES
    fatal = fatal or st["min"] is None or abs(st["min"]) > 8192 or abs(st["max"]) > 8192
    drop = st["top_word_fraction"] > 0.9 or st["distinct_word_count"] < 256
    return fatal, drop


def seam_sums(raw: bytes) -> tuple[float, int, float, int]:
    """Sum |a-b| over finite neighbour pairs straddling chunk seams vs inside chunks."""
    seam = inner = 0.0
    ns = ni = 0

    def val(r: int, c: int, k: int) -> float:
        return flowstats.half_bits_to_float(struct.unpack_from("<H", raw, ((r * W + c) * C + k) * 2)[0])

    def add(a: float, b: float, is_seam: bool) -> None:
        nonlocal seam, inner, ns, ni
        if math.isfinite(a) and math.isfinite(b):
            if is_seam:
                seam += abs(a - b)
                ns += 1
            else:
                inner += abs(a - b)
                ni += 1

    for k in range(C):
        for r in range(0, H, 9):
            for c0 in range(CHUNK_W, W, CHUNK_W):
                add(val(r, c0 - 1, k), val(r, c0, k), True)
                add(val(r, c0 - 1 - CHUNK_W // 2, k), val(r, c0 - CHUNK_W // 2, k), False)
        for c in range(0, W, 16):
            for r0 in range(CHUNK_H, H, CHUNK_H):
                add(val(r0 - 1, c, k), val(r0, c, k), True)
                add(val(r0 - 1 - CHUNK_H // 2, c, k), val(r0 - CHUNK_H // 2, c, k), False)
    return seam, ns, inner, ni


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-dir", default=".data")
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    if not data_root.is_absolute():
        data_root = args.repo_root / data_root
    recipe = args.recipe_dir
    dl = data_root / "downloads" / DATASET_ID
    member_dir = dl / "members"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"

    # ---------------------------------------------------------------- selection
    cd = dl / "upstream" / "central_directory.bin"
    if hashlib.sha256(cd.read_bytes()).hexdigest() != CD_SHA256:
        fail("central directory sha256 mismatch")
    sel = subprocess.run([sys.executable, "-I", str(recipe / "scripts" / "selection.py"), str(cd)],
                         check=True, capture_output=True, text=True).stdout
    if sel != (recipe / "sources.tsv").read_text(encoding="utf-8"):
        fail("selection re-derived from the central directory differs from sources.tsv")
    with open(recipe / "sources.tsv", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    print(f"selection ok: {len(rows)} scenes re-derived from the central directory")

    # -------------------------------------------------------------------- index
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for r in index:
        missing = [k for k in INDEX_KEYS if k not in r]
        if missing:
            fail(f"index row lacks {missing}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["float_format"], r["endianness"],
                r["element_size_bytes"], r["value_count"], r["sample_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "float", 16, "ieee754", "little", 2, VALUES, VALUES * 2):
            fail(f"index row fields wrong: {r['sample_path']}")
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r
    on_disk = {str(p.relative_to(data_root)) for p in out_dir.iterdir()}
    if on_disk != set(by_path):
        fail(f"stray or missing sample files: {sorted(on_disk ^ set(by_path))[:5]}")

    # ------------------------------------------------------------ per sample
    drops, sha_seen = [], set()
    seam = inner = 0.0
    ns = ni = 0
    nan_total = 0
    for row in rows:
        base = f"{row['scene_id']}.flow_FW_left_{row['frame_id']}"
        data = (member_dir / f"{base}.flo5").read_bytes()
        meta = json.loads((member_dir / f"{base}.json").read_text())
        if (len(data) != int(row["uncompressed_size"]) or f"{zlib.crc32(data) & 0xFFFFFFFF:08x}" != row["crc32"]
                or hashlib.sha256(data).hexdigest() != meta["member_sha256"] or meta["member_name"] != row["member_name"]):
            fail(f"member {base} does not match its pins")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/scene_{row['scene_id']}_frame_{row['frame_id']}.f16"
        dec = spring_h5.decode_file(data, "flow")
        if dec.dataset.shape != (H, W, C) or dec.dataset.typecode != "e":
            fail(f"{base}: decoded shape/type {dec.dataset.shape} {dec.dataset.typecode}")
        st = flowstats.word_stats(dec.raw, decode=flowstats.half_bits_to_float)
        fatal, drop = own_policy(st)
        if fatal:
            fail(f"{base}: violates the missing-value policy ({st['nan_value_count']} NaN, range {st['min']}..{st['max']})")
        if drop:
            drops.append(f"scene_{row['scene_id']}_frame_{row['frame_id']}.f16")
            if rel in by_path:
                fail(f"{rel} should have been dropped")
            continue
        if rel not in by_path:
            fail(f"{rel} missing from index")
        sample = (data_root / rel).read_bytes()
        if sample != dec.raw:
            fail(f"{rel} is not byte-identical to the re-decoded member")
        r = by_path[rel]
        digest = hashlib.sha256(sample).hexdigest()
        if digest != r["sample_sha256"] or digest in sha_seen:
            fail(f"{rel}: sha256 mismatch or duplicate sample")
        sha_seen.add(digest)
        for key, value in st.items():
            if r.get(key) != value:
                fail(f"{rel}: index {key}={r.get(key)!r} but recomputed {value!r}")
        if st["distinct_word_count"] < 2:
            fail(f"{rel} is constant")
        nan_total += st["nan_value_count"]
        s, a, i, b = seam_sums(sample)
        seam += s
        ns += a
        inner += i
        ni += b
        print(f"ok   {rel} nan={st['nan_value_count']} range={st['min']}..{st['max']} distinct={st['distinct_word_count']}")

    built = json.loads(stats_path.read_text())
    if sorted(d["sample"] for d in built["dropped_degenerate"]) != sorted(drops):
        fail(f"drop set {drops} differs from build_stats.json")
    seam_mean, inner_mean = seam / max(ns, 1), inner / max(ni, 1)
    ratio = seam_mean / inner_mean if inner_mean > 0 else float("inf")
    print(f"chunk-seam check: mean |diff| across seams {seam_mean:.6f} vs inside chunks {inner_mean:.6f} (ratio {ratio:.3f})")
    if ratio > MAX_SEAM_RATIO:
        fail(f"chunk-seam ratio {ratio:.3f} > {MAX_SEAM_RATIO}: chunks look mis-placed")

    # --------------------------------------------------------- scope and floors
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest lacks the series")
    total = sum(r["sample_size_bytes"] for r in index)
    if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != total:
        fail(f"manifest scope {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(index)}/{total}")
    if total > 1_000_000_000:
        fail(f"primary bytes {total} exceed the 1 GB cap")
    if len(index) * VALUES < 10_000 or VALUES < 1_000:
        fail("repository floors not met")
    print(f"verify ok: {len(index)} samples, {total} bytes, {len(index) * VALUES} values, NaN {nan_total}, dropped {len(drops)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
