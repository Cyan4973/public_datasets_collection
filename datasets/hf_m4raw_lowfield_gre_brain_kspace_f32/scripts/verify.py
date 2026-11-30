#!/usr/bin/env python3
"""Independently verify hf_m4raw_lowfield_gre_brain_kspace_f32.

* re-derives the file selection from the downloaded, sha256-pinned upstream
  TSVs and requires it to equal sources.tsv; re-checks every H5 sha256/CRC-32;
* for every sample, walks the H5 chunk B-tree, inflates each of the 256
  [18, 4, 256, 1] column chunks itself and compares it, byte lane by byte
  lane, against the sample bytes at the positions implied by the chunk's key
  offset (a placement check independent of the reader's scatter code; the 256
  chunks x 8 lanes cover every sample byte);
* recomputes statistics from the raw IEEE bit patterns (uint32 view, not
  float conversion): non-finite count, exact-zero count, integrality of each
  nonzero value from exponent/mantissa bits, min/max, PE-line and
  (slice, coil) plane support, and applies the same fatal policy as build.py;
* checks every index row, the floors, the 1 GB cap, and the manifest's
  sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import subprocess
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m4raw_h5  # noqa: E402
from validate_download import validate  # noqa: E402

DATASET_ID = "hf_m4raw_lowfield_gre_brain_kspace_f32"
SERIES_ID = "gre_kspace_complex64_reim_f32"
S, C, FE, PE = 18, 4, 256, 256
VALUE_COUNT = S * C * FE * PE * 2
SAMPLE_BYTES = VALUE_COUNT * 4
MAX_ZERO_FRACTION = 0.40
MIN_NONINT_NONZERO_FRACTION = 0.50
CAP = 1_000_000_000


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def check_placement(h5_bytes: bytes, sample: bytes, name: str) -> int:
    reader, links = m4raw_h5.open_file(h5_bytes)
    ds = reader.dataset("kspace", links["kspace"])
    if ds.shape != (S, C, FE, PE) or ds.chunk_shape != (S, C, FE, 1, 8):
        fail(f"{name}: dataset {ds.shape} chunk {ds.chunk_shape}")
    entries = reader.chunk_entries(ds.btree_address, 5)
    seen = set()
    row = PE * 8
    for stored, mask, offsets, address in entries:
        if mask != 0 or offsets[:3] != (0, 0, 0) or offsets[4] != 0:
            fail(f"{name}: unexpected chunk key {offsets} mask {mask}")
        pe = offsets[3]
        seen.add(pe)
        payload = zlib.decompress(h5_bytes[address: address + stored])
        if len(payload) != S * C * FE * 8:
            fail(f"{name}: chunk pe={pe} inflated to {len(payload)} bytes")
        for b in range(8):
            if payload[b::8] != sample[pe * 8 + b:: row]:
                fail(f"{name}: chunk pe={pe} lane {b} differs from sample bytes")
    if seen != set(range(PE)):
        fail(f"{name}: chunk PE offsets incomplete ({len(seen)})")
    return len(entries)


def bit_stats(sample: bytes) -> dict[str, object]:
    u = array.array("I")
    u.frombytes(sample)
    if sys.byteorder != "little":
        u.byteswap()
    nonfinite = zeros = integral_nz = 0
    for x in u:
        e = (x >> 23) & 0xFF
        if e == 0xFF:
            nonfinite += 1
            continue
        if not x & 0x7FFFFFFF:
            zeros += 1
            continue
        if e >= 150:  # unbiased exponent >= 23: always an integer
            integral_nz += 1
        elif e >= 127 and not (x & ((1 << (150 - e)) - 1)):
            integral_nz += 1
    f = array.array("f")
    f.frombytes(sample)
    if sys.byteorder != "little":
        f.byteswap()
    row = PE * 8
    line_bytes = S * C * FE * 8
    empty_pe = [p for p in range(PE) if sum(sample[p * 8 + b:: row].count(0) for b in range(8)) == line_bytes]
    plane = FE * PE * 8
    empty_planes = [k for k in range(S * C) if sample[k * plane:(k + 1) * plane].count(0) == plane]
    nz = len(u) - zeros - nonfinite
    return {"n": len(u), "nonfinite": nonfinite, "zeros": zeros,
            "nonint_nonzero_fraction": (nz - integral_nz) / nz if nz else 0.0,
            "min": min(f), "max": max(f), "empty_pe": empty_pe, "empty_planes": empty_planes,
            "distinct_first_1m": len(set(u[:1 << 20]))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    repo = Path(args.repo_root)
    data_root = Path(args.data_dir) if Path(args.data_dir).is_absolute() else repo / args.data_dir
    recipe = Path(args.recipe_dir)
    dl = data_root / "downloads" / DATASET_ID

    derived = subprocess.run([sys.executable, str(recipe / "scripts" / "selection.py"),
                              str(dl / "upstream" / "acquisitions.tsv"),
                              str(dl / "upstream" / "file_inventory.tsv")],
                             check=True, capture_output=True, text=True).stdout
    if derived != (recipe / "sources.tsv").read_text():
        fail("re-derived selection differs from sources.tsv")
    with (recipe / "sources.tsv").open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if len(rows) != len(sources):
        fail(f"index has {len(rows)} rows, sources.tsv {len(sources)}")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    want_names = sorted(f"{s['scan_id']}_GRE01.bin" for s in sources)
    if on_disk != want_names:
        fail(f"sample directory content mismatch: {len(on_disk)} files")

    total = 0
    for src, row in zip(sources, rows):
        name = f"{src['scan_id']}_GRE01.bin"
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID,
                  "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                  "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
                  "endianness": "little", "element_size_bytes": 4,
                  "sample_size_bytes": SAMPLE_BYTES, "value_count": VALUE_COUNT,
                  "scan_id": src["scan_id"], "source_path": src["relative_path"],
                  "source_sha256": src["sha256"], "shape": [S, C, FE, PE, 2]}
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r}, expected {v!r}")
        h5 = dl / "multicoil_gre" / Path(src["relative_path"]).name
        validate(str(h5), int(src["bytes"]), src["sha256"], src["source_crc32"], decode=False)
        sample = (data_root / row["sample_path"]).read_bytes()
        if len(sample) != SAMPLE_BYTES:
            fail(f"{name}: size {len(sample)}")
        if hashlib.sha256(sample).hexdigest() != row["sample_sha256"]:
            fail(f"{name}: sample sha256 differs from index")
        nchunks = check_placement(h5.read_bytes(), sample, name)
        st = bit_stats(sample)
        zf = st["zeros"] / st["n"]
        problems = []
        if st["nonfinite"]:
            problems.append(f"{st['nonfinite']} non-finite")
        if zf > MAX_ZERO_FRACTION:
            problems.append(f"zero fraction {zf:.4f}")
        if st["nonint_nonzero_fraction"] < MIN_NONINT_NONZERO_FRACTION:
            problems.append(f"integer regime ({st['nonint_nonzero_fraction']:.4f})")
        if st["empty_pe"] or st["empty_planes"]:
            problems.append(f"empty PE lines {st['empty_pe'][:5]} / planes {st['empty_planes']}")
        if st["distinct_first_1m"] < 1000 or st["min"] == st["max"]:
            problems.append("degenerate values")
        if problems:
            fail(f"{name}: " + "; ".join(problems))
        if abs(round(zf, 6) - row["zero_fraction"]) > 1e-9:
            fail(f"{name}: zero fraction {zf} vs index {row['zero_fraction']}")
        if abs(round(st["nonint_nonzero_fraction"], 6) - row["nonint_nonzero_fraction"]) > 1e-9:
            fail(f"{name}: non-integral fraction mismatch")
        if st["min"] != row["min"] or st["max"] != row["max"]:
            fail(f"{name}: min/max {st['min']}/{st['max']} vs index {row['min']}/{row['max']}")
        total += len(sample)
        print(f"ok {name}: chunks={nchunks} zero={zf:.4f} nonint_nz={st['nonint_nonzero_fraction']:.4f} "
              f"min={st['min']:.4f} max={st['max']:.4f}", flush=True)

    values = len(rows) * VALUE_COUNT
    if values < 10_000 and total < 100_000:
        fail("below aggregate floor")
    if VALUE_COUNT < 1000:
        fail("median sample below 1,000 values")
    if total > CAP:
        fail(f"primary bytes {total} exceed cap")
    shas = [r["sample_sha256"] for r in rows]
    if len(set(shas)) != len(shas):
        fail("duplicate samples")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    primary = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primary) != 1 or primary[0]["id"] != SERIES_ID:
        fail("manifest primary series mismatch")
    if primary[0]["sample_count"] != len(rows) or primary[0]["total_size_bytes"] != total:
        fail(f"manifest scope {primary[0]['sample_count']}/{primary[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    print(f"verify ok: samples={len(rows)} values={values} bytes={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
