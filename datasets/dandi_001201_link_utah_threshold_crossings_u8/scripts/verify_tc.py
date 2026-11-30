#!/usr/bin/env python3
"""Independent verification of the LINK threshold-crossing uint8 samples.

Re-derives everything from the cached download without link_tc.py:
  * recomputes the equal-rank selection over the cached asset listing and
    requires it to equal sessions.tsv;
  * re-walks each session's HDF5 metadata with its own navigation over the
    low-level reader and requires dtype/shape/layout/filters/description/
    addresses to equal the pins and data_ranges.tsv;
  * re-checks the SHA-256 of every fetched span;
  * re-narrows every float64 span with a different method (int() per value,
    float round-trip comparison, explicit -0.0 count), byte-compares it with the
    sample file and re-checks the policy (every value a finite integer in
    0..255, not constant, no duplicate sample);
  * recounts timestamp pauses, recomputes every index field and the summary,
    and checks the sample-file set and the manifest's sample_count /
    total_size_bytes / expected_aggregate_sha256.
"""

from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001201_link_utah_threshold_crossings_u8"
SERIES_ID = "link_utah_m1_threshold_crossings_20ms_u8"
N, K = 312, 60
CHANNELS = 96
DESCRIPTION = "Threshold crossings (threshold = -4.5RMS) across time, in 20ms bins"
F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
NEG_ZERO = 1 << 63
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def die(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def narrow_independent(raw: bytes) -> bytes:
    """float64 LE -> uint8 by int(); reject anything that does not round-trip exactly."""
    vals = array.array("d")
    vals.frombytes(raw)
    words = array.array("Q")
    words.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
        words.byteswap()
    if words.count(NEG_ZERO):
        raise ValueError(f"{words.count(NEG_ZERO)} negative-zero values")
    try:
        out = bytes(map(int, vals))  # ValueError for NaN or outside 0..255, OverflowError for Inf
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"value outside the finite 0..255 domain ({exc})") from None
    if array.array("d", list(out)) != vals:  # list(): bytes would be read as raw machine bytes
        raise ValueError("non-integer value")
    return out


def pauses_independent(raw: bytes, rows: int) -> tuple[int, float, float]:
    t = array.array("d")
    t.frombytes(raw)
    if sys.byteorder != "little":
        t.byteswap()
    if len(t) != rows:
        raise ValueError("timestamp count")
    steps = [t[i + 1] - t[i] for i in range(rows - 1)]
    if any(not (s >= 0.0185) for s in steps):
        raise ValueError("timestamp step below one 20 ms bin")
    return sum(1 for s in steps if s > 0.0215), t[0], t[-1]


def stats_independent(u8: bytes) -> dict[str, object]:
    hist: dict[int, int] = {}
    for v in set(u8):
        hist[v] = u8.count(bytes([v]))
    mode = min(hist, key=lambda v: (-hist[v], v))
    return {
        "min": min(hist),
        "max": max(hist),
        "distinct_values": len(hist),
        "zero_fraction": round(hist.get(0, 0) / len(u8), 6),
        "mode_value": mode,
        "mode_share": round(hist[mode] / len(u8), 6),
        "silent_channels": sum(1 for c in range(CHANNELS) if not any(u8[c::CHANNELS])),
        "value_sum": sum(v * n for v, n in hist.items()),
    }, hist


def walk(store: H.BlockStore, size: int) -> dict[str, int]:
    f = H.H5File(store, size)
    address = f.root_header
    for part in ("analysis", "ThresholdCrossings"):
        links = f.group_links(address)
        address = links[part]
        if address is None:
            die(f"{part} is a soft link")
    attrs = f.attributes(f.messages(address))
    if attrs.get("description") != DESCRIPTION or attrs.get("neurodata_type") != "ElectricalSeries":
        die(f"ThresholdCrossings attributes {attrs.get('description')!r} {attrs.get('neurodata_type')!r}")
    links = f.group_links(address)
    data = f.dataset(links["data"])
    ts = f.dataset(links["timestamps"])
    for name, info in (("data", data), ("timestamps", ts)):
        dt = bytes(info["datatype"])
        if dt[:20] != F64LE or any(dt[20:]):
            die(f"{name} datatype {dt.hex()}")
        if info["layout_class"] != 1 or info["filters"]:
            die(f"{name} not contiguous/unfiltered")
    rows, cols = data["shape"]
    if cols != CHANNELS or tuple(ts["shape"]) != (rows,):
        die(f"shape {data['shape']} / {ts['shape']}")
    if data["attributes"].get("conversion") != 1.0:
        die("conversion != 1")
    return {"rows": rows, "data_address": data["contiguous_address"], "data_bytes": data["contiguous_size"],
            "timestamps_address": ts["contiguous_address"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    args = ap.parse_args()
    root, recipe = args.data_root, args.recipe_dir
    dl = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID

    with (recipe / "sessions.tsv").open(encoding="utf-8", newline="") as handle:
        sessions = list(csv.DictReader(handle, delimiter="\t"))
    listing = json.loads((dl / "metadata" / "assets_listing.json").read_text(encoding="utf-8"))["results"]
    if len(listing) != N:
        die(f"listing has {len(listing)} assets")
    by_path = sorted(listing, key=lambda r: r["path"])
    expected_ids = []
    for j in range(K):
        expected_ids.append(by_path[((2 * j + 1) * N) // (2 * K)]["asset_id"])
    if expected_ids != [s["asset_id"] for s in sessions]:
        die("selection differs from the equal-rank rule")

    ranges: dict[tuple[str, str], dict[str, str]] = {}
    with (dl / "data_ranges.tsv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            ranges[(row["asset_id"], row["kind"])] = row
    shas: dict[tuple[str, str], str] = {}
    with (dl / "range_sha256.tsv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            shas[(row["asset_id"], row["kind"])] = row["sha256"]
    if len(ranges) != 2 * K or set(ranges) != set(shas):
        die("data_ranges.tsv / range_sha256.tsv incomplete")

    index_rows = [json.loads(line) for line in
                  (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines()]
    if len(index_rows) != K:
        die(f"index has {len(index_rows)} rows, expected {K}")
    seen: set[str] = set()
    total_hist: dict[int, int] = {}
    total_bytes = 0
    for s, row in zip(sessions, index_rows):
        aid, label = s["asset_id"], s["session_label"]
        size = int(s["size_bytes"])
        layout = walk(H.BlockStore(dl / "sessions" / aid / "meta", size), size)
        for key, value in layout.items():
            if int(s[key]) != value:
                die(f"{label} {key} {value} != pinned {s[key]}")
        d = ranges[(aid, "data")]
        if (int(d["start"]), int(d["end"])) != (layout["data_address"], layout["data_address"] + layout["data_bytes"] - 1):
            die(f"{label} data range mismatch")
        t = ranges[(aid, "timestamps")]
        if (int(t["start"]), int(t["end"])) != (layout["timestamps_address"], layout["timestamps_address"] + 8 * layout["rows"] - 1):
            die(f"{label} timestamps range mismatch")
        raw = (dl / d["local_path"]).read_bytes()
        tsr = (dl / t["local_path"]).read_bytes()
        if len(raw) != layout["data_bytes"] or hashlib.sha256(raw).hexdigest() != shas[(aid, "data")]:
            die(f"{label} data span size/sha mismatch")
        if hashlib.sha256(tsr).hexdigest() != shas[(aid, "timestamps")]:
            die(f"{label} timestamps sha mismatch")
        try:
            u8 = narrow_independent(raw)
            pauses, t0, t1 = pauses_independent(tsr, layout["rows"])
        except ValueError as exc:
            die(f"{label}: {exc}")
        if pauses != int(s["pauses"]):
            die(f"{label} pauses {pauses} != pinned {s['pauses']}")
        name = f"{label}.bin"
        sample = (sample_dir / name).read_bytes()
        if sample != u8:
            die(f"{label} sample bytes differ from the re-narrowed source")
        stats, hist = stats_independent(u8)
        if stats["distinct_values"] < 2:
            die(f"{label} constant sample")
        digest = hashlib.sha256(u8).hexdigest()
        if digest in seen:
            die(f"{label} duplicate sample")
        seen.add(digest)
        for v, n in hist.items():
            total_hist[v] = total_hist.get(v, 0) + n
        for key in REQUIRED:
            if key not in row:
                die(f"{label} index row lacks {key}")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(u8), "value_count": len(u8), "sha256": digest,
            "shape": [layout["rows"], CHANNELS], "session_label": label, "asset_id": aid,
            "recording_pauses": pauses, "first_bin_time_s": t0, "last_bin_time_s": t1,
            "source_float64_sha256": hashlib.sha256(raw).hexdigest(), **stats,
        }
        for key, value in want.items():
            if row.get(key) != value:
                die(f"{label} index {key}={row.get(key)!r} != {value!r}")
        total_bytes += len(u8)
        print(f"verified {label} rows={layout['rows']} max={stats['max']} zero={stats['zero_fraction']} pauses={pauses}")

    files = sorted(p.name for p in sample_dir.iterdir())
    if files != sorted(f"{s['session_label']}.bin" for s in sessions):
        die("sample directory content differs from the expected session set")
    aggregate = hashlib.sha256("".join(r["sha256"] for r in index_rows).encode("ascii")).hexdigest()
    ingest = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if ingest["aggregate_sha256"] != aggregate or ingest["bytes"] != total_bytes or ingest["samples"] != K:
        die("ingest_stats.json disagrees")
    if ingest["value_histogram"] != {str(v): n for v, n in sorted(total_hist.items())}:
        die("ingest_stats.json histogram disagrees")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [x for x in manifest["series"] if x["id"] == SERIES_ID]
    if len(series) != 1:
        die("manifest series missing")
    if series[0]["sample_count"] != K or series[0]["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
            f"!= realized {K}/{total_bytes}")
    pinned = manifest["processing"].get("expected_aggregate_sha256", "")
    if pinned and pinned != aggregate:
        die(f"aggregate sha {aggregate} != manifest {pinned}")
    print(f"verify ok: {K} samples, {total_bytes} bytes, aggregate {aggregate}, "
          f"max value {max(total_hist)}, zero share {total_hist.get(0, 0) / total_bytes:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
