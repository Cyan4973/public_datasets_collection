#!/usr/bin/env python3
"""Independent verification of the DANDI:001038 raw 470 nm fiber-photometry samples.

Re-derives every sample without the build code path. Only the low-level nwb_hdf5 primitives
(object headers, symbol-table links, attributes, chunk B-tree) are shared. Verify walks
/acquisition/FiberPhotometryResponseSeries with its own checks. It inflates the cached chunk with
``zlib.decompress`` (the build uses ``inflate_exact``) and de-interleaves fibers with
``struct.iter_unpack`` (the build uses array slicing). It re-applies the value policy with its own
code (bit tests via ``struct``, ``math``, ``collections.Counter``) and the duplicate rule. Then it
byte-compares every sample, recomputes every index field, and checks the file set, the dropped
list, the ingest stats, the aggregate SHA-256 and the manifest counts.
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001038_snc_dopamine_fiber_photometry_rebinned_fluorescence_f64"
SERIES_ID = "snc_dopamine_470nm_raw_fluorescence_f64"
EXPECTED_SESSIONS = 130
F64_TYPE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
DESCRIPTION = ("Raw green fluorescence collected during 470 nm illumination re-binned to 100 Hz "
               "and acquired with one or two optical fibers.")
NAN_WORDS = (0xFFF8000000000000, 0x7FF8000000000000)
LIMIT = 10.0
MIN_FINITE = 1000
MAX_NAN_SHARE = 0.25
MIN_DISTINCT = 256
MAX_TOP_SHARE = 0.5
INDEX_KEYS = {
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "float_format", "endianness",
    "element_size_bytes", "sample_size_bytes", "value_count", "asset_id", "session_label", "subject", "cohort",
    "fiber", "n_fibers", "rows", "rate_hz", "starting_time_s", "nan_count", "leading_nan_run",
    "trailing_nan_run", "interior_nan_count", "min", "max", "distinct_finite_values", "top_value_share",
    "float32_exact_values", "sha256",
}


class VerifyError(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise VerifyError(message)


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def walk(f: H.H5File) -> tuple[dict, float]:
    address = f.root_header
    for name in ("acquisition", "FiberPhotometryResponseSeries"):
        links = f.group_links(address)
        check(links.get(name) is not None, f"link {name!r} missing")
        address = links[name]
    attrs = f.attributes(f.messages(address))
    check(attrs.get("neurodata_type") == "FiberPhotometryResponseSeries"
          and attrs.get("namespace") == "ndx-fiber-photometry", "series type changed")
    check(attrs.get("description") == DESCRIPTION, "series description changed")
    links = f.group_links(address)
    check(sorted(links) == ["data", "fiber_photometry_table_region", "starting_time"], f"members {sorted(links)}")
    data = f.dataset(links["data"])
    dtype = bytes(data["datatype"])
    check(dtype[:20] == F64_TYPE and not any(dtype[20:]), "data is not little-endian float64")
    shape = tuple(data["shape"])
    check(len(shape) == 1 or (len(shape) == 2 and shape[1] == 2), f"shape {shape}")
    check(data["layout_class"] == 2 and tuple(data["chunk_shape"]) == shape and int(data["element_size"]) == 8,
          "data is not one chunk covering the dataspace")
    check([(fid, vals) for fid, _, vals in data["filters"]] == [(1, (4,))], f"filters {data['filters']}")
    a = data["attributes"]
    check([a.get(k) for k in ("unit", "conversion", "offset", "resolution")] == ["n.a.", 1.0, 0.0, -1.0],
          "unit/conversion/offset/resolution changed")
    entries = f.chunks(int(data["chunk_btree"]), len(shape))
    check(len(entries) == 1, f"{len(entries)} chunks")
    entry = entries[0]
    check(set(entry["offsets"]) == {0} and entry["filter_mask"] == 0, "chunk offsets/filter mask")
    st = f.dataset(links["starting_time"])
    check(st["shape"] == () and st["layout_class"] == 1, "starting_time not a contiguous scalar")
    check(st["attributes"].get("rate") == 100.0 and st["attributes"].get("unit") == "seconds", "starting_time rate/unit")
    (t0,) = struct.unpack("<d", f.read(int(st["contiguous_address"]), 8))
    check(math.isfinite(t0) and t0 >= 0, f"starting_time {t0}")
    return {"rows": shape[0], "fibers": 1 if len(shape) == 1 else 2, "address": int(entry["address"]),
            "stored": int(entry["stored_bytes"])}, t0


def independent_decode(download_dir: Path, pin: dict[str, str]) -> tuple[list[bytes], float]:
    size = int(pin["size_bytes"])
    sdir = download_dir / "sessions" / pin["asset_id"]
    f = H.H5File(H.BlockStore(sdir / "meta", size, 4096), size)
    geo, t0 = walk(f)
    check((geo["rows"], geo["fibers"], geo["address"], geo["stored"])
          == (int(pin["rows"]), int(pin["n_fibers"]), int(pin["chunk_address"]), int(pin["chunk_stored_bytes"])),
          f"{pin['asset_id']}: geometry differs from sessions.tsv")
    files = sorted(sdir.glob("chunk_*.bin"))
    check(len(files) == 1, f"{pin['asset_id']}: expected one chunk file, found {len(files)}")
    _, address, stored = files[0].stem.split("_")
    check((int(address), int(stored)) == (geo["address"], geo["stored"]), "chunk file name differs from layout")
    payload = files[0].read_bytes()
    check(len(payload) == geo["stored"], "chunk file size")
    try:
        raw = zlib.decompress(payload)
    except zlib.error as exc:
        raise VerifyError(f"{pin['asset_id']}: zlib error {exc}") from exc
    check(len(raw) == geo["rows"] * geo["fibers"] * 8, f"{pin['asset_id']}: inflated {len(raw)} bytes")
    if geo["fibers"] == 1:
        return [raw], t0
    a, b = bytearray(), bytearray()
    for lo, hi in struct.iter_unpack("<QQ", raw):
        a += struct.pack("<Q", lo)
        b += struct.pack("<Q", hi)
    return [bytes(a), bytes(b)], t0


def policy(data: bytes) -> tuple[dict, list[str]]:
    words = [w for (w,) in struct.iter_unpack("<Q", data)]
    n = len(words)
    is_nan = []
    finite = []
    f32 = 0
    for i, w in enumerate(words):
        exp_all_ones = (w & 0x7FF0000000000000) == 0x7FF0000000000000
        if exp_all_ones:
            check(w in NAN_WORDS, f"non-finite word {w:#018x} at row {i}")
            is_nan.append(True)
            continue
        is_nan.append(False)
        (v,) = struct.unpack("<d", struct.pack("<Q", w))
        check(-LIMIT <= v <= LIMIT, f"value {v!r} at row {i} out of range")
        finite.append(v)
        if abs(v) <= 3.4028234663852886e38 and float(struct.unpack("<f", struct.pack("<f", v))[0]) == v:
            f32 += 1
    lead = next((i for i, x in enumerate(is_nan) if not x), n)
    trail = next((i for i, x in enumerate(reversed(is_nan)) if not x), n - lead) if lead < n else 0
    nan = sum(is_nan)
    counter = collections.Counter(finite)
    top = max(counter.values()) if counter else 0
    stats = {"value_count": n, "nan_count": nan, "leading_nan_run": lead, "trailing_nan_run": trail,
             "interior_nan_count": nan - lead - trail, "min": min(finite) if finite else None,
             "max": max(finite) if finite else None, "distinct_finite_values": len(counter),
             "top_value_share": round(top / len(finite), 6) if finite else 1.0, "float32_exact_values": f32}
    reasons = []
    if len(finite) < MIN_FINITE:
        reasons.append("finite")
    if n and nan / n > MAX_NAN_SHARE:
        reasons.append("nan_share")
    if len(counter) < MIN_DISTINCT:
        reasons.append("distinct")
    if finite and top / len(finite) > MAX_TOP_SHARE:
        reasons.append("top_share")
    return stats, reasons


def verify_outputs(data_root: Path, recipe_dir: Path, check_manifest: bool = True) -> dict:
    download_dir = data_root / "downloads" / DATASET_ID
    pins = read_tsv(recipe_dir / "sessions.tsv")
    if check_manifest:
        check(len(pins) == EXPECTED_SESSIONS, f"{len(pins)} pinned sessions")
        check(collections.Counter(p["cohort"] for p in pins)
              == {c: EXPECTED_SESSIONS // 5 for c in ("Anxa", "Calb", "Dat", "Raldh", "VGlut")}, "cohort balance")
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    stats_doc = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    expected_rows = []
    dropped = []
    seen: dict[str, str] = {}
    aggregate = hashlib.sha256()
    for pin in pins:
        traces, t0 = independent_decode(download_dir, pin)
        for fiber, data in enumerate(traces):
            name = f"dandi001038_{pin['session_label']}_fiber{fiber}"
            stats, reasons = policy(data)
            digest = hashlib.sha256(data).hexdigest()
            if reasons:
                dropped.append(name)
                continue
            if digest in seen:
                dropped.append(name)
                continue
            seen[digest] = name
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
            on_disk = (data_root / rel).read_bytes()
            check(on_disk == data, f"{rel}: bytes differ from the independent decode")
            aggregate.update(data)
            expected_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "float",
                "bit_width": 64, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(data), "asset_id": pin["asset_id"], "session_label": pin["session_label"],
                "subject": pin["subject"], "cohort": pin["cohort"], "fiber": fiber, "n_fibers": int(pin["n_fibers"]),
                "rows": int(pin["rows"]), "rate_hz": 100.0, "starting_time_s": t0, "sha256": digest, **stats,
            })
    check(len(rows) == len(expected_rows), f"index has {len(rows)} rows, expected {len(expected_rows)}")
    for got, want in zip(rows, expected_rows):
        check(set(got) == INDEX_KEYS, f"index keys differ: {sorted(set(got) ^ INDEX_KEYS)}")
        for key in INDEX_KEYS:
            check(got[key] == want[key], f"{want['sample_path']}: index {key}={got[key]!r} != {want[key]!r}")
        check(got["value_count"] * 8 == got["sample_size_bytes"], "value_count/sample_size mismatch")
        check(got["distinct_finite_values"] >= MIN_DISTINCT and got["max"] > got["min"], "degenerate sample kept")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    check(on_disk == sorted(Path(r["sample_path"]).name for r in expected_rows), "sample directory file set differs")
    check(sorted(d["sample"] for d in stats_doc["dropped"]) == sorted(dropped), "dropped list differs")
    total_bytes = sum(r["sample_size_bytes"] for r in expected_rows)
    check(stats_doc["samples"] == len(expected_rows) and stats_doc["bytes"] == total_bytes, "ingest stats counts")
    check(stats_doc["aggregate_sha256"] == aggregate.hexdigest(), "aggregate sha256 differs from ingest stats")
    if check_manifest:
        manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
        series = [s for s in manifest["series"] if s.get("role") == "primary"]
        check(len(series) == 1 and series[0]["id"] == SERIES_ID, "manifest primary series")
        check(series[0]["sample_count"] == len(expected_rows), f"manifest sample_count {series[0]['sample_count']} != {len(expected_rows)}")
        check(series[0]["total_size_bytes"] == total_bytes, f"manifest total_size_bytes {series[0]['total_size_bytes']} != {total_bytes}")
        pinned = manifest["processing"].get("expected_aggregate_sha256", "")
        if pinned:
            check(pinned == aggregate.hexdigest(), "aggregate sha256 differs from manifest pin")
    return {"samples": len(expected_rows), "bytes": total_bytes, "dropped": len(dropped),
            "aggregate_sha256": aggregate.hexdigest()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = verify_outputs(args.data_root, args.recipe_dir)
    except (VerifyError, ValueError, H.MissingBlock) as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"verify ok samples={result['samples']} bytes={result['bytes']} dropped={result['dropped']} "
          f"aggregate_sha256={result['aggregate_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
