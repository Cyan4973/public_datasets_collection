#!/usr/bin/env python3
"""Independent verification of the ExoMolOP TauREx cross-section samples.

Re-walks each source HDF5 header (pinned offsets must match), re-reads every
one of the 2 x 594 source spectra straight from the downloaded file,
re-applies the fill rule with its own struct-based statistics, and checks
that the emitted sample set, every sample's bytes, every index row and the
manifest totals agree exactly with that re-derivation.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import mmap
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5walk  # noqa: E402

DATASET_ID = "exomolop_taurex_r15000_molecular_xsec_f64"
PRIMARY = "exomolop_xsec_cm2_per_molecule_f64"
AUX = {
    "exomolop_wavenumber_grid_cm1_f64": ("bin_edges", 76744),
    "exomolop_pressure_grid_bar_f64": ("p", 22),
    "exomolop_temperature_grid_k_f64": ("t", 27),
}
N_P, N_T, N_BIN = 22, 27, 76744
SPEC_BYTES = N_BIN * 8
MAX_ZERO_FRACTION = 0.5  # same rule as build: > 50 % exact zeros -> dropped
MIN_DISTINCT_VALUES = 1000
FLOOR_VALUES = 10_000
MAX_PRIMARY_BYTES = 1_000_000_000


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL {DATASET_ID}: {message}")


def independent_stats(payload: bytes) -> tuple[int, float, float, int]:
    zeros = 0
    lo_pos = math.inf
    hi = -math.inf
    seen: set[float] = set()
    for (v,) in struct.iter_unpack("<d", payload):
        if not math.isfinite(v):
            fail("non-finite value in a source spectrum")
        if v < 0.0:
            fail(f"negative cross section {v!r}")
        if v == 0.0:
            zeros += 1
        elif v < lo_pos:
            lo_pos = v
        if v > hi:
            hi = v
        seen.add(v)
    return zeros, (lo_pos if lo_pos != math.inf else 0.0), hi, len(seen)


def main() -> int:
    recipe_dir = Path(__file__).resolve().parents[1]
    data_root = Path(sys.argv[1]).resolve()
    downloads = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    with (recipe_dir / "sources.tsv").open(encoding="utf-8") as handle:
        sources = list(csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE))
    for src in sources:
        if src["sha256"] == "-":
            src["sha256"] = ""
    if not index_path.is_file():
        fail("missing samples.jsonl")
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for row in rows:
        if row["sample_path"] in by_path:
            fail(f"duplicate index path {row['sample_path']}")
        by_path[row["sample_path"]] = row

    expected_paths: set[str] = set()
    aggregate = hashlib.sha256()
    kept_total = 0
    dropped_total = 0
    grids = []
    for src in sources:
        mol, key = src["molecule"], src["line_list_key"]
        path = downloads / src["url"].rsplit("/", 1)[1]
        if not path.is_file() or path.stat().st_size != int(src["size_bytes"]):
            fail(f"missing or wrong-sized source {path}")
        if src["sha256"]:
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                while block := handle.read(16 * 1024 * 1024):
                    digest.update(block)
            if digest.hexdigest() != src["sha256"]:
                fail(f"{mol}: source SHA-256 mismatch")
        with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as raw:
            h = h5walk.H5(raw)
            links = h.group_links(h.root_header)
            datasets = {name: h.dataset(links[name]) for name in ("xsecarr", "bin_edges", "p", "t")}
            xs = datasets["xsecarr"]
            if (
                tuple(xs["shape"]) != (N_P, N_T, N_BIN)
                or not h5walk.is_ieee_f64_le(xs["datatype"])
                or xs["layout"].get("class") != 1
                or xs["filtered"]
                or xs["layout"]["address"] != int(src["xsecarr_offset"])
                or xs["layout"]["size"] != N_P * N_T * SPEC_BYTES
            ):
                fail(f"{mol}: xsecarr is not the pinned contiguous (22,27,76744) <f8 block")
            if datasets["bin_edges"]["layout"]["address"] != int(src["grid_offset"]):
                fail(f"{mol}: bin_edges offset changed")
            # auxiliary grids: byte-identical to the source datasets
            for series, (name, count) in AUX.items():
                ds = datasets[name]
                if tuple(ds["shape"]) != (count,) or not h5walk.is_ieee_f64_le(ds["datatype"]) or ds["layout"].get("class") != 1:
                    fail(f"{mol}: auxiliary dataset {name} layout changed")
                rel = f"samples/{DATASET_ID}/{series}/{key}.bin"
                expected_paths.add(rel)
                row = by_path.get(rel)
                if row is None:
                    fail(f"missing auxiliary index row {rel}")
                payload = bytes(raw[ds["layout"]["address"] : ds["layout"]["address"] + count * 8])
                if (data_root / rel).read_bytes() != payload:
                    fail(f"auxiliary sample differs from source: {rel}")
                if row["role"] != "auxiliary" or row["value_count"] != count or row["sample_size_bytes"] != count * 8:
                    fail(f"auxiliary index row wrong: {rel}")
                if name == "bin_edges":
                    grids.append(payload)
            values_p = [v for (v,) in struct.iter_unpack("<d", bytes(raw[datasets["p"]["layout"]["address"] : datasets["p"]["layout"]["address"] + N_P * 8]))]
            values_t = [v for (v,) in struct.iter_unpack("<d", bytes(raw[datasets["t"]["layout"]["address"] : datasets["t"]["layout"]["address"] + N_T * 8]))]
            base = xs["layout"]["address"]
            kept = 0
            for p_i in range(N_P):
                for t_i in range(N_T):
                    start = base + (p_i * N_T + t_i) * SPEC_BYTES
                    payload = bytes(raw[start : start + SPEC_BYTES])
                    zeros, lo_pos, hi, distinct = independent_stats(payload)
                    rel = f"samples/{DATASET_ID}/{PRIMARY}/{key}__p{p_i:02d}_t{t_i:02d}.bin"
                    keep = zeros / N_BIN <= MAX_ZERO_FRACTION and distinct >= MIN_DISTINCT_VALUES
                    if not keep:
                        if rel in by_path or (data_root / rel).exists():
                            fail(f"spectrum that fails the fill rule was emitted: {rel}")
                        dropped_total += 1
                        continue
                    row = by_path.get(rel)
                    if row is None:
                        fail(f"kept spectrum missing from index: {rel}")
                    sample = data_root / rel
                    if not sample.is_file() or sample.read_bytes() != payload:
                        fail(f"sample bytes differ from source spectrum: {rel}")
                    expected = {
                        "dataset_id": DATASET_ID, "series_id": PRIMARY, "role": "primary",
                        "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                        "endianness": "little", "element_size_bytes": 8,
                        "sample_size_bytes": SPEC_BYTES, "value_count": N_BIN,
                        "molecule": mol, "line_list_key": key, "p_index": p_i, "t_index": t_i,
                        "pressure_bar": values_p[p_i], "temperature_k": values_t[t_i],
                        "source_offset": start, "zero_count": zeros, "min_positive": lo_pos,
                        "max": hi, "distinct_values": distinct,
                        "sample_sha256": hashlib.sha256(payload).hexdigest(),
                    }
                    for field, value in expected.items():
                        if row.get(field) != value:
                            fail(f"index field {field} mismatch for {rel}: {row.get(field)!r} != {value!r}")
                    if hi <= lo_pos:
                        fail(f"degenerate spectrum {rel}")
                    expected_paths.add(rel)
                    aggregate.update(payload)
                    kept += 1
            print(f"verified {mol} {key}: kept={kept} of {N_P * N_T}", flush=True)
            kept_total += kept
    if len(grids) == 2 and grids[0] != grids[1]:
        fail("wavenumber grids differ between files")
    if set(by_path) != expected_paths:
        fail(f"index has unexpected rows: {sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = {p.relative_to(data_root).as_posix() for p in samples_root.rglob("*") if p.is_file()}
    if on_disk != expected_paths:
        fail(f"sample files differ from re-derived set: extra={sorted(on_disk - expected_paths)[:5]} missing={sorted(expected_paths - on_disk)[:5]}")

    # manifest totals must match the realized output
    for series in manifest["series"]:
        sid = series["id"]
        srows = [r for r in rows if r["series_id"] == sid]
        size = sum(r["sample_size_bytes"] for r in srows)
        if series["sample_count"] != len(srows) or series["total_size_bytes"] != size:
            fail(f"manifest totals for {sid}: manifest {series['sample_count']}/{series['total_size_bytes']} realized {len(srows)}/{size}")
    primary_bytes = kept_total * SPEC_BYTES
    if kept_total * N_BIN < FLOOR_VALUES or primary_bytes > MAX_PRIMARY_BYTES:
        fail(f"primary volume outside policy: samples={kept_total} bytes={primary_bytes}")
    print(f"verify ok: primary_samples={kept_total} dropped={dropped_total} primary_bytes={primary_bytes} "
          f"aggregate_sha256={aggregate.hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
