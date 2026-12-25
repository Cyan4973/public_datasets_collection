#!/usr/bin/env python3
"""Independent verification of the DANDI:000168 loose-seal cell-attached voltage samples.

Re-derives everything from the cached download without lsr.py:
  * requires the cached asset listing to hold every pinned asset of
    recordings.tsv with the pinned path, size, blob, sha2-256 and etag, and the
    version JSON to carry the CC-BY-4.0 license;
  * re-walks each file's HDF5 metadata with its own navigation over the
    low-level reader and requires neurodata_type, unit, conversion, gain, rate,
    dtype, shape, layout (contiguous, unfiltered) and data address to equal the
    pins;
  * re-applies the value policy with a different method (struct.iter_unpack,
    math.isfinite, struct float32 round trip on the distinct levels, and a
    lattice test whose step comes from the median one-level gap);
  * byte-compares every sample with its fetched source pieces;
  * recomputes every index field and the summary, rejects duplicates, and
    checks the sample-file set and the manifest's sample_count /
    total_size_bytes.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_000168_gcamp8_loose_seal_cell_attached_voltage_f64"
SERIES_ID = "loose_seal_cell_attached_voltage_f64"
N = 13
BLOCK = 8192
PIECE = 20_000_000
F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def die(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def values_independent(raw: bytes) -> dict[str, object]:
    if not raw or len(raw) % 8:
        raise ValueError("span length")
    vals = [v for (v,) in struct.iter_unpack("<d", raw)]
    count = len(vals)
    counts: dict[float, int] = {}
    for i, v in enumerate(vals):
        if not math.isfinite(v):
            raise ValueError(f"non-finite value at {i}")
        counts[v] = counts.get(v, 0) + 1
    levels = sorted(counts)
    lo, hi = levels[0], levels[-1]
    if lo <= -1.0 or hi >= 1.0:
        raise ValueError(f"range {lo}..{hi} V")
    if len(levels) < 12:
        raise ValueError(f"{len(levels)} distinct values")
    best = max(counts.values())
    if best > 0.50 * count:
        raise ValueError(f"top value share {best}/{count}")
    top_value = min(v for v, n in counts.items() if n == best)
    # Lattice, method 2: the step is the median of the one-level gaps (gaps
    # below 1.5 x the smallest gap), refined over the whole span; every level
    # must sit an integer number of steps above the minimum.
    gaps = [b - a for a, b in zip(levels, levels[1:])]
    smallest = min(gaps)
    unit_gaps = sorted(g for g in gaps if g < 1.5 * smallest)
    median_gap = unit_gaps[len(unit_gaps) // 2]
    span = int(round((hi - lo) / median_gap))
    step = (hi - lo) / span
    if not 3.28890e-5 <= step <= 3.28902e-5 or not 3.28890e-5 <= median_gap <= 3.28902e-5:
        raise ValueError(f"lattice step {step!r} / median gap {median_gap!r}")
    for v in levels:
        x = (v - lo) / step
        if abs(x - round(x)) > 0.01:
            raise ValueError(f"level {v!r} off the lattice ({x})")
    f32 = 0
    for v, n in counts.items():
        if struct.unpack("<f", struct.pack("<f", v))[0] == v:
            f32 += n
    if f32 > 0.01 * count:
        raise ValueError(f"{f32}/{count} float32-exact values")
    repeats = 0
    prev = None
    for v in vals:
        if v == prev:
            repeats += 1
        prev = v
    return {"min": lo, "max": hi, "distinct_values": len(levels), "top_value": top_value, "top_count": best,
            "float32_exact_values": f32, "repeated_consecutive_values": repeats, "lattice_span_steps": span}


def walk(store: H.BlockStore, size: int, series: str, movie: int) -> dict[str, int]:
    """Own navigation: root -> acquisition -> series group -> data / gain / starting_time."""
    f = H.H5File(store, size)
    root = f.group_links(f.root_header)
    acq_addr = root.get("acquisition")
    if acq_addr is None:
        die("no /acquisition")
    acq = f.group_links(acq_addr)
    target = acq.get(series)
    if target is None:
        raise ValueError(f"missing {series!r}")
    for name, addr in acq.items():
        m = re.fullmatch(r"loose seal recording for movie (\d+)", name)
        if m and int(m.group(1)) < movie and addr is not None:
            if f.attributes(f.messages(addr)).get("neurodata_type") == "CurrentClampSeries":
                raise ValueError(f"selection rule: {name!r} is an earlier CurrentClampSeries")
    gattrs = f.attributes(f.messages(target))
    if gattrs.get("neurodata_type") != "CurrentClampSeries":
        raise ValueError(f"neurodata_type {gattrs.get('neurodata_type')!r}")
    members = f.group_links(target)
    info = f.dataset(members["data"])
    dtype = bytes(info["datatype"])
    if dtype[:20] != F64LE or any(dtype[20:]):
        raise ValueError("data dtype")
    shape = tuple(info["shape"])
    if len(shape) != 1:
        raise ValueError(f"shape {shape}")
    if info["layout_class"] != 1 or info["filters"] or int(info["contiguous_size"]) != 8 * shape[0]:
        raise ValueError("data layout is not contiguous unfiltered 8 x N bytes")
    attrs = info["attributes"]
    if attrs.get("unit") != "volts" or attrs.get("conversion") != 1.0:
        raise ValueError(f"unit/conversion {attrs.get('unit')!r} {attrs.get('conversion')!r}")
    for member, check in (("gain", lambda v, a: v == 0.02),
                          ("starting_time", lambda v, a: a.get("rate") == 50000.0 and a.get("unit") == "seconds")):
        d = f.dataset(members[member])
        if d["layout_class"] == 1:
            raw = f.read(int(d["contiguous_address"]), 8)
        else:
            raw = bytes(d["compact_data"])[:8]
        value = struct.unpack("<d", raw)[0]
        if not check(value, d["attributes"]):
            raise ValueError(f"{member} {value!r} {d['attributes']}")
    return {"rows": shape[0], "data_address": int(info["contiguous_address"])}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    root, recipe = args.data_root, args.recipe_dir
    dl = root / "downloads" / DATASET_ID
    with (recipe / "recordings.tsv").open(encoding="utf-8", newline="") as handle:
        recs = list(csv.DictReader(handle, delimiter="\t"))
    if len(recs) != N:
        die(f"{len(recs)} pinned recordings")
    if len({r["animal"] for r in recs}) != N:
        die("recordings are not from distinct animals")
    version = json.loads((dl / "metadata" / "version.json").read_text(encoding="utf-8"))
    if version.get("license") != ["spdx:CC-BY-4.0"] or version.get("identifier") != "DANDI:000168":
        die(f"license/identity {version.get('license')} {version.get('identifier')}")
    listing = {a["asset_id"]: a for a in json.loads((dl / "metadata" / "assets.json").read_text())["results"]}
    for r in recs:
        a = listing.get(r["asset_id"])
        if a is None:
            die(f"asset {r['asset_id']} not in cached listing")
        dig = (a.get("metadata") or {}).get("digest", {})
        if (a["path"], a["size"], a["blob"], dig.get("dandi:sha2-256"), dig.get("dandi:dandi-etag")) != \
                (r["path"], int(r["size_bytes"]), r["blob_id"], r["sha256"], r["dandi_etag"]):
            die(f"asset {r['asset_id']} differs from recordings.tsv")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != N:
        die(f"index has {len(rows)} rows, expected {N}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(f"{r['label']}.bin" for r in recs):
        die(f"sample files {on_disk} differ from the pinned labels")
    digests = set()
    total_bytes = 0
    for rec, row in zip(recs, rows):
        label = rec["label"]
        size = int(rec["size_bytes"])
        store = H.BlockStore(dl / "recordings" / label / "meta", size, BLOCK)
        try:
            layout = walk(store, size, rec["series"], int(rec["movie"]))
        except (ValueError, KeyError, H.MissingBlock) as exc:
            die(f"{label}: HDF5 walk: {exc}")
        if layout != {"rows": int(rec["rows"]), "data_address": int(rec["data_address"])}:
            die(f"{label}: walked layout {layout} != pins")
        n_bytes = 8 * layout["rows"]
        source = hashlib.sha256()
        got = 0
        for k, offset in enumerate(range(0, n_bytes, PIECE)):
            piece = (dl / "recordings" / label / f"data_piece_{k:02d}.bin").read_bytes()
            if len(piece) != min(PIECE, n_bytes - offset):
                die(f"{label}: piece {k} has {len(piece)} bytes")
            source.update(piece)
            got += len(piece)
        if got != n_bytes:
            die(f"{label}: pieces cover {got} bytes, expected {n_bytes}")
        sample = (sample_dir / f"{label}.bin").read_bytes()
        digest = hashlib.sha256(sample).hexdigest()
        if len(sample) != n_bytes or digest != source.hexdigest():
            die(f"{label}: sample bytes differ from the source data span")
        if digest in digests:
            die(f"{label}: duplicate sample")
        digests.add(digest)
        try:
            stats = values_independent(sample)
        except ValueError as exc:
            die(f"{label}: value policy: {exc}")
        expected = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{label}.bin",
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": n_bytes, "value_count": layout["rows"],
            "sha256": digest, "label": label, "asset_id": rec["asset_id"], "animal": rec["animal"],
            "sensor_group": rec["group"], "movie": int(rec["movie"]),
            "source_series": f"/acquisition/{rec['series']}/data",
        }
        for key in REQUIRED:
            if key not in row:
                die(f"{label}: index row lacks {key}")
        for key, want in {**expected, **stats}.items():
            if row.get(key) != want:
                die(f"{label}: index {key}={row.get(key)!r} != recomputed {want!r}")
        total_bytes += n_bytes
        print(f"verify {label} rows={layout['rows']} distinct={stats['distinct_values']} "
              f"span_steps={stats['lattice_span_steps']} top={stats['top_count'] / layout['rows']:.4f} "
              f"f32={stats['float32_exact_values']} repeats={stats['repeated_consecutive_values'] / layout['rows']:.3f}")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        die("manifest must declare exactly the one series")
    s = series[0]
    if s["sample_count"] != N or s["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {N}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        die("primary output above 1 GB")
    print(f"verify ok: {N} samples, {total_bytes} bytes, {len({r['animal'] for r in recs})} animals")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
