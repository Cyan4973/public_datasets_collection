#!/usr/bin/env python3
"""Independent verification of the DANDI:000485 + 000888 fish-heading samples.

Re-derives every sample without the build code path: it navigates the cached
HDF5 metadata itself (only the low-level nwb_hdf5 primitives are shared),
locates every chunk inside the fetched run files by their file names, inflates
with ``zlib.decompress``, re-applies the value and timestamp policy with
``struct.iter_unpack`` / ``math`` (not the build's array-based code), and then
byte-compares every sample, recomputes every index field and checks the file
set, the ingest stats and the manifest counts.
"""

from __future__ import annotations

import argparse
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

DATASET_ID = "dandi_haesemeyer_zebrafish_plaid_fish_heading_f64"
SERIES_ID = "fish_heading_rad_f64"
FISH_HEADING = ("processing", "Recorded behavior data", "Heading", "Fish heading")
EXPECTED_SESSIONS = {"000485": 37, "000888": 52}
TWO_PI = 2.0 * math.pi
CANONICAL_NAN = bytes.fromhex("000000000000f87f")  # 0x7FF8000000000000, little-endian
NAN_LIMIT = 0.50
DISTINCT_LIMIT = 1000
STEP = 0.004
STEP_TOL = 1e-6
STEP_SHARE = 0.99
STEP_MAX = 1.0
F64_TYPE = bytes.fromhex("11203f000800000000004000340b0034ff030000")


class VerifyError(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise VerifyError(message)


def sessions_of(recipe_dir: Path) -> list[dict[str, str]]:
    with (recipe_dir / "sessions.tsv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def walk(f: H.H5File) -> tuple[dict, dict]:
    """Follow the symbol-table links step by step and return (data, timestamps) dataset info."""
    address = f.root_header
    for name in FISH_HEADING:
        links = f.group_links(address)
        check(links.get(name) is not None, f"link {name!r} missing")
        address = links[name]
    attrs = f.attributes(f.messages(address))
    check(attrs.get("neurodata_type") == "SpatialSeries", "Fish heading is not a SpatialSeries")
    check(attrs.get("description") == "Absolute fish heading in radians.", "Fish heading description changed")
    links = f.group_links(address)
    data = f.dataset(links["data"])
    stamps = f.dataset(links["timestamps"])
    for label, info, rank in (("data", data, 2), ("timestamps", stamps, 1)):
        dtype = bytes(info["datatype"])
        check(dtype[:20] == F64_TYPE and not any(dtype[20:]), f"{label} is not little-endian float64")
        check(info["layout_class"] == 2 and len(info["shape"]) == rank, f"{label} layout/rank changed")
        check([f[0] for f in info["filters"]] == [1] and info["filters"][0][2] == (4,), f"{label} filters changed")
    check(data["shape"][1] == 1 and data["chunk_shape"][1] == 1, "data is not (N, 1)")
    check(stamps["shape"][0] == data["shape"][0] and stamps["chunk_shape"][0] == data["chunk_shape"][0],
          "timestamps shape/chunking differ from data")
    check(data["attributes"].get("unit") == "radians" and data["attributes"].get("conversion") == 1.0
          and "offset" not in data["attributes"], "data unit/conversion changed")
    check(stamps["attributes"].get("unit") == "seconds", "timestamps unit changed")
    return data, stamps


def inflate_all(f: H.H5File, info: dict, rank: int, session_dir: Path, kind: str) -> bytes:
    n = int(info["shape"][0])
    c = int(info["chunk_shape"][0])
    runs = []
    for path in sorted(session_dir.glob(f"{kind}_run_*.bin")):
        runs.append((int(path.stem.rsplit("_", 1)[1]), path.read_bytes()))
    check(bool(runs), f"no {kind} run files")
    keyed = {}
    for entry in f.chunks(int(info["chunk_btree"]), rank):
        offs = tuple(entry["offsets"])
        check(all(o == 0 for o in offs[1:]) and offs[0] % c == 0, f"{kind} chunk offset {offs}")
        check(offs[0] not in keyed and entry["filter_mask"] == 0, f"{kind} duplicate or filter-skipping chunk")
        keyed[offs[0]] = (int(entry["address"]), int(entry["stored_bytes"]))
    check(sorted(keyed) == list(range(0, n, c)), f"{kind} chunk grid incomplete")
    parts = []
    for start in range(0, n, c):
        address, stored = keyed[start]
        hosts = [(base, blob) for base, blob in runs if base <= address and address + stored <= base + len(blob)]
        check(len(hosts) == 1, f"{kind} chunk at {address} is not inside exactly one run file")
        base, blob = hosts[0]
        try:
            plain = zlib.decompress(blob[address - base : address - base + stored])
        except zlib.error as exc:
            raise VerifyError(f"{kind} chunk at {address}: {exc}") from exc
        check(len(plain) == 8 * c, f"{kind} chunk at {address} inflated to {len(plain)} bytes")
        parts.append(plain[: 8 * min(c, n - start)])
    out = b"".join(parts)
    check(len(out) == 8 * n, f"{kind} decoded size mismatch")
    return out


def independent_decode(download_dir: Path, session: dict) -> tuple[bytes, bytes, int]:
    size = int(session["size_bytes"])
    sdir = download_dir / "sessions" / session["asset_id"]
    f = H.H5File(H.BlockStore(sdir / "meta", size, 4096), size)
    data, stamps = walk(f)
    check(int(data["shape"][0]) == int(session["rows"]), "rows differ from sessions.tsv")
    check(int(data["chunk_shape"][0]) == int(session["chunk_rows"]), "chunk_rows differ from sessions.tsv")
    return (inflate_all(f, data, 2, sdir, "data"), inflate_all(f, stamps, 1, sdir, "timestamps"),
            int(data["chunk_shape"][0]))


def policy(raw: bytes) -> dict:
    nan = lead = longest = run = negz = zeros = 0
    seen_finite = False
    finite = []
    for i in range(0, len(raw), 8):
        word = raw[i : i + 8]
        (value,) = struct.unpack("<d", word)
        if math.isnan(value) or math.isinf(value):
            check(word == CANONICAL_NAN, f"non-canonical non-finite value {word.hex()} at {i // 8}")
            nan += 1
            run += 1
            longest = max(longest, run)
            if not seen_finite:
                lead += 1
            continue
        seen_finite = True
        run = 0
        check(0.0 <= value < TWO_PI, f"heading {value!r} outside [0, 2pi)")
        if value == 0.0:
            zeros += 1
            if math.copysign(1.0, value) < 0:
                negz += 1
        finite.append(value)
    check(bool(finite), "no finite values")
    check(nan / (len(raw) // 8) <= NAN_LIMIT, "too many NaN")
    distinct = len(set(finite))
    check(distinct >= DISTINCT_LIMIT, f"only {distinct} distinct values (degenerate)")
    vals = [v for (v,) in struct.iter_unpack("<d", raw)]
    repeats = sum(1 for a, b in zip(vals, vals[1:]) if a == b)
    f32 = sum(1 for v in finite if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    return {
        "min": min(finite), "max": max(finite), "nan_count": nan,
        "nan_fraction": round(nan / (len(raw) // 8), 8), "leading_nan_run": lead, "max_nan_run": longest,
        "zero_count": zeros, "negative_zero_count": negz, "distinct_finite_values": distinct,
        "float32_exact_values": f32, "repeated_consecutive_values": repeats, "finite_sum": math.fsum(finite),
    }


def clock(raw: bytes) -> dict:
    t = [v for (v,) in struct.iter_unpack("<d", raw)]
    check(all(math.isfinite(v) for v in t) and t[0] >= 0.0, "bad timestamps")
    d = [b - a for a, b in zip(t, t[1:])]
    check(min(d) > 0.0, "timestamps not strictly increasing")
    good = sum(1 for s in d if abs(s - STEP) <= STEP_TOL)
    check(good >= STEP_SHARE * len(d), f"only {good}/{len(d)} 4 ms frame steps")
    check(max(d) <= STEP_MAX, f"frame step {max(d)} s too long")
    d.sort()
    return {"first_time_s": t[0], "last_time_s": t[-1], "median_step_s": d[len(d) // 2],
            "irregular_steps": len(d) - good, "max_step_s": d[-1]}


def same(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return float(a) == float(b)
    return a == b


def verify(data_root: Path, recipe_dir: Path) -> None:
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    sessions = sessions_of(recipe_dir)
    check(len(sessions) == sum(EXPECTED_SESSIONS.values()), "sessions.tsv size changed")
    for ds, count in EXPECTED_SESSIONS.items():
        check(sum(1 for s in sessions if s["dandiset"] == ds) == count, f"DANDI:{ds} session count changed")
    check(len(rows) == len(sessions), f"index has {len(rows)} rows, expected {len(sessions)}")
    names = sorted(p.name for p in sample_dir.iterdir())
    check(names == sorted(f"{s['sample_name']}.bin" for s in sessions), "sample file set differs from sessions.tsv")
    digests = set()
    total_bytes = 0
    for session, row in zip(sessions, rows):
        label = session["session_label"]
        try:
            data, stamps, chunk_rows = independent_decode(download_dir, session)
            stats = policy(data)
            tstats = clock(stamps)
            sample = (sample_dir / f"{session['sample_name']}.bin").read_bytes()
            check(sample == data, "sample bytes differ from the independently decoded source")
            digest = hashlib.sha256(sample).hexdigest()
            check(digest not in digests, "duplicate sample")
            digests.add(digest)
            expected = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{session['sample_name']}.bin",
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": len(sample), "value_count": len(sample) // 8,
                "sha256": digest, "shape": [len(sample) // 8], "axes": ["video_frame_250hz"], "unit": "radian",
                "dandiset": session["dandiset"], "session_label": label, "subject": session["subject"],
                "session_start": session["session_start"], "asset_id": session["asset_id"],
                "order": int(session["order"]), "chunk_rows": chunk_rows, **stats, **tstats,
            }
            check(set(row) == set(expected), f"index fields differ: {sorted(set(row) ^ set(expected))}")
            for key, want in expected.items():
                check(same(row[key], want), f"index {key}={row[key]!r} != recomputed {want!r}")
        except (VerifyError, ValueError, H.MissingBlock) as exc:
            raise SystemExit(f"VERIFY FAILED {label}: {exc}")
        total_bytes += len(sample)
        print(f"verified {session['sample_name']} values={len(sample) // 8} nan={stats['nan_count']} "
              f"distinct={stats['distinct_finite_values']}")
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    ingest = json.loads(stats_path.read_text(encoding="utf-8"))
    check(ingest["samples"] == len(rows) and ingest["bytes"] == total_bytes, "ingest_stats counts differ")
    aggregate = hashlib.sha256("".join(r["sha256"] for r in rows).encode("ascii")).hexdigest()
    check(ingest["aggregate_sha256"] == aggregate, "aggregate sha256 differs")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    check(len(series) == 1, "manifest series missing")
    check(series[0]["sample_count"] == len(rows), f"manifest sample_count {series[0]['sample_count']} != {len(rows)}")
    check(series[0]["total_size_bytes"] == total_bytes,
          f"manifest total_size_bytes {series[0]['total_size_bytes']} != {total_bytes}")
    print(f"verify ok: {len(rows)} samples, {total_bytes} bytes, aggregate {aggregate}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        verify(args.data_root, args.recipe_dir)
    except VerifyError as exc:
        raise SystemExit(f"VERIFY FAILED: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
