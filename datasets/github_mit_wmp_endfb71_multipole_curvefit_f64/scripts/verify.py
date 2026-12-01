#!/usr/bin/env python3
"""Verify: re-derive every curvefit sample from the pinned tarball and check the index.

Checks (any failure exits non-zero):
- tarball size and SHA-256 still match the pin
- every nuclides.md entry has exactly one sample, and vice versa
- each sample is byte-identical to /<nuclide>/curvefit re-read from the tar
  member, and that payload sits at the dataset's contiguous address
- shape == (n_windows, cf_order + 1, n_reactions) with n_windows/cf_order from
  nuclides.md, n_reactions in {2, 3}; n_windows also equals the lengths of the
  same group's `windows` and `broaden_poly` datasets
- all values finite (no missing-value sentinels exist or are tolerated),
  no sample constant or all-zero, overall zero share below 2 %
- index fields (sizes, counts, min/max from stored f64, zero counts, sha256)
  and manifest sample_count / total_size_bytes match the realized output
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wmp_h5  # noqa: E402
from wmp_common import (  # noqa: E402
    DATASET_ID, EXPECTED_NUCLIDES, EXPECTED_VALUES, MEMBER_PREFIX, SERIES_ID, TARBALL,
    TARBALL_BYTES, TARBALL_SHA256, parse_nuclides_md, sample_name,
)

REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    dl = root / "downloads" / DATASET_ID
    tar_path = dl / TARBALL
    if tar_path.stat().st_size != TARBALL_BYTES:
        fail("tarball size changed")
    h = hashlib.sha256()
    with tar_path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    if h.hexdigest() != TARBALL_SHA256:
        fail("tarball SHA-256 changed")
    table = parse_nuclides_md(dl / "nuclides.md")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_member = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 64, "little", 8, "ieee754"):
            fail(f"index typing mismatch: {r['sample_path']}")
        if r["source_member"] in by_member:
            fail(f"duplicate index row for {r['source_member']}")
        by_member[r["source_member"]] = r
    if len(rows) != EXPECTED_NUCLIDES:
        fail(f"index has {len(rows)} rows, expected {EXPECTED_NUCLIDES}")

    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.glob("*.bin")}
    if len(on_disk) != EXPECTED_NUCLIDES:
        fail(f"{len(on_disk)} sample files on disk, expected {EXPECTED_NUCLIDES}")

    total_values = 0
    total_bytes = 0
    total_zeros = 0
    seen_files = set()
    with tarfile.open(tar_path, "r:gz") as tar:
        for m in tar.getmembers():
            if not m.isfile():
                continue
            fn = m.name[len(MEMBER_PREFIX):]
            if fn not in table:
                fail(f"tar member {m.name} not in nuclides.md")
            r = by_member.get(m.name)
            if r is None:
                fail(f"no sample for {m.name}")
            exp = table[fn]
            blob = tar.extractfile(m).read()
            f, group, ents = wmp_h5.open_wmp_group(blob)
            if group != exp["nuclide"] or r["nuclide"] != group:
                fail(f"{fn}: nuclide mismatch {group} / {exp['nuclide']} / {r['nuclide']}")
            ds = f.dataset(ents["curvefit"], "curvefit")
            nw, ncoef, nreact = ds.shape
            if (nw, ncoef) != (exp["windows"], exp["cf_order"] + 1) or nreact not in (2, 3):
                fail(f"{fn}: shape {ds.shape} vs nuclides.md {exp}")
            win = f.dataset(ents["windows"], "windows")
            bp = f.dataset(ents["broaden_poly"], "broaden_poly")
            if win.shape != (nw, 2) or bp.shape != (nw,):
                fail(f"{fn}: windows/broaden_poly shapes {win.shape}/{bp.shape} disagree with {nw} windows")
            src = wmp_h5.read_f64_le(f, ds)
            if blob[ds.address:ds.address + ds.nbytes] != src or ds.nbytes != 8 * nw * ncoef * nreact:
                fail(f"{fn}: payload not at contiguous address")
            expected_name = sample_name(fn, group)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{expected_name}"
            if r["sample_path"] != rel:
                fail(f"{fn}: sample_path {r['sample_path']} != {rel}")
            out = (root / rel).read_bytes()
            if out != src:
                fail(f"{fn}: sample bytes differ from source curvefit")
            vals = struct.unpack(f"<{len(out) // 8}d", out)
            if not all(math.isfinite(v) for v in vals):
                fail(f"{fn}: non-finite value")
            if min(vals) == max(vals):
                fail(f"{fn}: constant sample")
            zeros = sum(1 for v in vals if v == 0.0)
            if zeros == len(vals):
                fail(f"{fn}: all-zero sample")
            checks = {
                "value_count": len(vals), "sample_size_bytes": len(out), "shape": [nw, ncoef, nreact],
                "n_windows": nw, "cf_order": exp["cf_order"], "n_reactions": nreact, "zero_count": zeros,
                "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(out).hexdigest(),
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    fail(f"{fn}: index {k}={r.get(k)!r} != recomputed {v!r}")
            seen_files.add(expected_name)
            total_values += len(vals)
            total_bytes += len(out)
            total_zeros += zeros
    if seen_files != on_disk:
        fail(f"stray or missing sample files: {sorted(on_disk ^ seen_files)[:10]}")
    if total_values != EXPECTED_VALUES:
        fail(f"total values {total_values} != {EXPECTED_VALUES}")
    if total_zeros / total_values >= 0.02:
        fail(f"overall zero share {total_zeros / total_values:.4f} >= 2 %")

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primaries) != 1 or primaries[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series wmp_curvefit_f64")
    s = primaries[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    counts = sorted(r["value_count"] for r in rows)
    n = len(counts)
    median = (counts[n // 2 - 1] + counts[n // 2]) / 2 if n % 2 == 0 else counts[n // 2]
    if median < 1000:
        fail(f"median sample {median} values < 1000")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if stats["zero_values"] != total_zeros or stats["total_values"] != total_values:
        fail("ingest_stats.json disagrees with recomputed totals")
    print(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} median={median} "
          f"zero_share={total_zeros / total_values:.6f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
