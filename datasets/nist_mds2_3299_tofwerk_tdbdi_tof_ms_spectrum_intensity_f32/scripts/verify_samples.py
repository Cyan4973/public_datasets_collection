#!/usr/bin/env python3
"""Independently re-derive and check the mds2-3299 TofData spectrum samples.

Usage: verify_samples.py <data_root> <manifest.toml>

  * re-inflates every pinned member from the downloads (size, CRC-32),
    re-validates the run and re-runs the deterministic selection; the
    selected (run, write, buf) list must equal the index, and every sample
    file must be byte-identical to its re-decoded TofData chunk
  * re-computes, with struct (not the build's array path), per sample: no
    NaN/inf/negative values, >= 50 non-zero bins, >= 20 distinct non-zero
    values, >= 50 % exact zeros, every non-zero value within 1 ulp of
    float32(k * LSB) for integer k >= 1 where LSB = FullScale*1000/2^14/
    PreampGain of that run, and stored-float32 min/max, SHA-256, counts
  * one LSB for all runs, 40 samples per run, no duplicate samples, no stray
    files, manifest sample_count / total_size_bytes equal to the output
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tofh5  # noqa: E402

DATASET_ID = "nist_mds2_3299_tofwerk_tdbdi_tof_ms_spectrum_intensity_f32"
SERIES_ID = "tofdata_buffer_spectrum_mv_f32"
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def check_values(data: bytes, lsb: float) -> dict:
    nz = 0
    distinct = set()
    lo = math.inf
    hi = -math.inf
    for (x,) in struct.iter_unpack("<f", data):
        if x != x or x in (math.inf, -math.inf):
            fail("non-finite value")
        if x < lo:
            lo = x
        if x > hi:
            hi = x
        if x != 0.0:
            nz += 1
            distinct.add(x)
    if lo < 0:
        fail(f"negative value {lo}")
    worst = 0
    for x in distinct:
        k = int(x / lsb + 0.5)
        if k < 1:
            fail(f"non-zero value {x} below one LSB {lsb}")
        ux = struct.unpack("<I", struct.pack("<f", x))[0]
        ur = struct.unpack("<I", struct.pack("<f", k * lsb))[0]
        worst = max(worst, abs(ux - ur))
    return {"nonzero_count": nz, "distinct_nonzero": len(distinct), "min": lo, "max": hi,
            "lattice_worst_ulp": worst}


def main() -> None:
    data_root = Path(sys.argv[1])
    manifest = tomllib.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    dl = data_root / "downloads" / DATASET_ID / "members"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_run: dict[str, list[dict]] = {}
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                fail(f"index row lacks {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["float_format"], r["value_count"], r["sample_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754", tofh5.NBINS, tofh5.SPECTRUM_BYTES):
            fail(f"index row type fields wrong: {r['sample_path']}")
        by_run.setdefault(r["run"], []).append(r)

    pins = tofh5.read_pins(HERE / "members.tsv")
    if sorted(by_run) != sorted(p["stem"] for p in pins):
        fail("index runs differ from the pinned members")
    seen_sha: set[str] = set()
    lsbs = set()
    total_nz = 0
    for pin in pins:
        stem = pin["stem"]
        buf = tofh5.inflate_member(dl / f"{stem}.h5.deflate", pin["uncompressed_size"], pin["crc32"])
        run = tofh5.open_run(buf)
        lsb = run["lsb_mv"]
        lsbs.add(lsb)
        expect = [k for k, _d, _s, _sk in tofh5.select(run)]
        got = [(r["write"], r["buf"]) for r in by_run[stem]]
        if got != expect:
            fail(f"{stem}: index selection {got[:3]}... differs from re-derived {expect[:3]}...")
        if len(got) != tofh5.SPECTRA_PER_RUN:
            fail(f"{stem}: {len(got)} samples")
        for r in by_run[stem]:
            path = data_root / r["sample_path"]
            if path.parent != out_dir or path.name != f"{stem}__w{r['write']:05d}_b{r['buf']:02d}.bin":
                fail(f"unexpected sample path {r['sample_path']}")
            data = path.read_bytes()
            if data != tofh5.chunk_bytes(run, (r["write"], r["buf"])):
                fail(f"{path.name}: bytes differ from the re-decoded TofData chunk")
            sha = hashlib.sha256(data).hexdigest()
            if sha != r["sha256"] or sha in seen_sha:
                fail(f"{path.name}: SHA-256 mismatch or duplicate sample")
            seen_sha.add(sha)
            st = check_values(data, lsb)
            if st["nonzero_count"] < tofh5.MIN_NONZERO or st["distinct_nonzero"] < tofh5.MIN_DISTINCT:
                fail(f"{path.name}: degenerate spectrum {st}")
            if 1.0 - st["nonzero_count"] / tofh5.NBINS < tofh5.MIN_ZERO_FRACTION:
                fail(f"{path.name}: dense baseline, not zero-suppressed")
            if st["lattice_worst_ulp"] > tofh5.MAX_LATTICE_ULP:
                fail(f"{path.name}: off the LSB lattice by {st['lattice_worst_ulp']} ulp")
            for k in ("nonzero_count", "distinct_nonzero", "min", "max", "lattice_worst_ulp"):
                if st[k] != r[k]:
                    fail(f"{path.name}: {k} {st[k]} != index {r[k]}")
            if r["lsb_mv"] != lsb or st["min"] >= st["max"]:
                fail(f"{path.name}: LSB or constant-sample check failed")
            total_nz += st["nonzero_count"]
        print(f"verified {stem}: {len(got)} samples, lsb={lsb}", flush=True)
        del buf, run
    if len(lsbs) != 1:
        fail(f"runs use different LSBs: {sorted(lsbs)}")
    files = sorted(p.name for p in out_dir.iterdir())
    if files != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory does not match the index")
    total = sum(r["sample_size_bytes"] for r in rows)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    if total > 1_000_000_000:
        fail("primary output above 1 GB")
    print(f"verify ok: samples={len(rows)} bytes={total} values={len(rows) * tofh5.NBINS} "
          f"nonzero_values={total_nz} lsb_mv={lsbs.pop()}")


if __name__ == "__main__":
    main()
