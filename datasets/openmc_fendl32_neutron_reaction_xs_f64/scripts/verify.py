#!/usr/bin/env python3
"""Independently verify the FENDL-3.2 MT2/MT102 294 K cross-section samples.

Checks, all fatal on failure:
* index rows: required keys, kinds, sizes, sha256, sample files present and
  no stray files in the sample directories
* manifest sample_count / total_size_bytes per series equal the realized output
* re-streams the archive and re-derives the expected selection per nuclide
  (reaction present, len == grid - threshold_idx, >= 1000 values, first of any
  exact-duplicate vector in (Z, A, metastable) order) and compares it with the
  index
* each sample equals the decoded HDF5 dataset byte-for-byte AND occurs as a
  contiguous substring of the HDF5 member (parser-independent check)
* values are finite, not constant, min/max match the index (stored float64)
* acceptance floors on primary series
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tarfile
import tomllib
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openmc_h5 import H5Error, Reader  # noqa: E402

DATASET_ID = "openmc_fendl32_neutron_reaction_xs_f64"
NEUTRON_RE = re.compile(r"^fendl-3\.2-hdf5/neutron/([A-Za-z]{1,2}\d{1,3}(?:_m\d)?)\.h5$")
PRIMARY = {
    "elastic_mt002_294k_xs_barn_f64": "reaction_002",
    "capture_mt102_294k_xs_barn_f64": "reaction_102",
}
AUX = "energy_grid_294k_ev_f64"
MIN_VALUES = 1000
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format", "nuclide",
            "Z", "A", "metastable", "sha256", "min", "max", "role"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--skip-manifest-totals", action="store_true", help="only for the synthetic self-test")
    args = ap.parse_args()
    data_root = args.data_root
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        fail("empty index")

    by_series: dict[str, dict[str, dict]] = defaultdict(dict)
    for i, row in enumerate(rows, 1):
        missing = [k for k in REQUIRED if k not in row]
        if missing:
            fail(f"index row {i} missing {missing}")
        sid = row["series_id"]
        if row["dataset_id"] != DATASET_ID or sid not in list(PRIMARY) + [AUX]:
            fail(f"index row {i}: bad dataset/series {row['dataset_id']}/{sid}")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"],
                row["float_format"]) != ("float", 64, "little", 8, "ieee754"):
            fail(f"index row {i}: wrong numeric declaration")
        if row["role"] != ("auxiliary" if sid == AUX else "primary"):
            fail(f"index row {i}: wrong role {row['role']}")
        path = data_root / row["sample_path"]
        raw = path.read_bytes()
        if len(raw) != row["sample_size_bytes"] or len(raw) != 8 * row["value_count"]:
            fail(f"{row['sample_path']}: size mismatch")
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            fail(f"{row['sample_path']}: sha256 mismatch")
        if row["nuclide"] in by_series[sid]:
            fail(f"duplicate {sid}/{row['nuclide']} in index")
        row["_raw"] = raw
        by_series[sid][row["nuclide"]] = row

    for sid in list(PRIMARY) + [AUX]:
        d = data_root / "samples" / DATASET_ID / sid
        on_disk = sorted(p.name for p in d.glob("*"))
        indexed = sorted(Path(r["sample_path"]).name for r in by_series[sid].values())
        if on_disk != indexed:
            fail(f"{sid}: sample directory has files not matching the index")

    if not args.skip_manifest_totals:
        manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
        declared = {s["id"]: s for s in manifest["series"]}
        if set(declared) != set(PRIMARY) | {AUX}:
            fail(f"manifest series {sorted(declared)} unexpected")
        for sid, s in declared.items():
            got_n = len(by_series[sid])
            got_b = sum(r["sample_size_bytes"] for r in by_series[sid].values())
            if s["sample_count"] != got_n or s["total_size_bytes"] != got_b:
                fail(f"manifest {sid}: declared {s['sample_count']}/{s['total_size_bytes']} != realized {got_n}/{got_b}")

    # Re-derive the expected selection from the archive.
    derived: dict[str, list[tuple]] = defaultdict(list)  # sid -> [(sortkey, nuc, raw, member_buf_ok)]
    nuclides_seen = 0
    with tarfile.open(args.archive, mode="r|xz") as tf:
        for member in tf:
            m = NEUTRON_RE.match(member.name) if member.isfile() else None
            if not m:
                continue
            nuc = m.group(1)
            nuclides_seen += 1
            buf = tf.extractfile(member).read()
            try:
                r = Reader(buf)
                at = r.object_attrs(f"/{nuc}")
                key = (at["Z"], at["A"], at["metastable"], nuc)
                e = r.read_dataset(f"/{nuc}/energy/294K")
                nes = e.shape[0]
                kept_any = False
                for sid, group in PRIMARY.items():
                    p = f"/{nuc}/reactions/{group}/294K/xs"
                    if not r.has(p):
                        continue
                    ds = r.read_dataset(p)
                    thr = ds.attrs["threshold_idx"]
                    if ds.shape[0] != nes - thr:
                        fail(f"{nuc} {sid}: length {ds.shape[0]} != {nes} - {thr}")
                    if ds.shape[0] < MIN_VALUES:
                        continue
                    row = by_series[sid].get(nuc)
                    if row is not None:
                        if row["_raw"] != ds.raw:
                            fail(f"{sid}/{nuc}: sample bytes differ from decoded HDF5 dataset")
                        if buf.find(row["_raw"]) < 0:
                            fail(f"{sid}/{nuc}: sample bytes are not a contiguous run of the HDF5 member")
                        if row["threshold_idx"] != thr or row["energy_grid_points"] != nes:
                            fail(f"{sid}/{nuc}: threshold/grid metadata mismatch")
                        kept_any = True
                    derived[sid].append((key, nuc, hashlib.sha256(ds.raw).hexdigest()))
                arow = by_series[AUX].get(nuc)
                if arow is not None:
                    if arow["_raw"] != e.raw or buf.find(arow["_raw"]) < 0:
                        fail(f"{AUX}/{nuc}: energy grid bytes mismatch")
                elif kept_any:
                    fail(f"{nuc}: primary sample without auxiliary energy grid")
            except H5Error as exc:
                fail(f"{member.name}: {exc}")

    print(f"archive_neutron_nuclides={nuclides_seen}")
    for sid in PRIMARY:
        expected = []
        seen = set()
        for key, nuc, digest in sorted(derived[sid]):
            if digest in seen:
                continue
            seen.add(digest)
            expected.append(nuc)
        if sorted(expected) != sorted(by_series[sid]):
            extra = sorted(set(by_series[sid]) - set(expected))
            lack = sorted(set(expected) - set(by_series[sid]))
            fail(f"{sid}: index selection differs from re-derived selection (extra={extra}, missing={lack})")

    primary_counts = []
    for sid, rows_s in by_series.items():
        for nuc, row in rows_s.items():
            n = row["value_count"]
            vals = struct.unpack(f"<{n}d", row["_raw"])
            if not all(math.isfinite(v) for v in vals):
                fail(f"{sid}/{nuc}: non-finite values")
            vmin, vmax = min(vals), max(vals)
            if vmin == vmax:
                fail(f"{sid}/{nuc}: constant series")
            if vmin != row["min"] or vmax != row["max"]:
                fail(f"{sid}/{nuc}: index min/max disagree with stored values")
            if sid == AUX:
                if vmin <= 0 or any(b < a for a, b in zip(vals, vals[1:])):
                    fail(f"{AUX}/{nuc}: energy grid not positive non-decreasing")
            else:
                if n < MIN_VALUES:
                    fail(f"{sid}/{nuc}: below {MIN_VALUES} values")
                if sum(1 for v in vals if v < 0) != row["negative_values"]:
                    fail(f"{sid}/{nuc}: negative count mismatch")
                primary_counts.append(n)
        print(f"series {sid}: samples={len(rows_s)} values={sum(r['value_count'] for r in rows_s.values())} "
              f"bytes={sum(r['sample_size_bytes'] for r in rows_s.values())}")
    primary_counts.sort()
    total = sum(primary_counts)
    median = primary_counts[len(primary_counts) // 2]
    if total < 10000 or median < MIN_VALUES:
        fail(f"floors not met: values={total} median={median}")
    print(f"primary_samples={len(primary_counts)} primary_values={total} median_values~={median}")
    print("verify=ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
