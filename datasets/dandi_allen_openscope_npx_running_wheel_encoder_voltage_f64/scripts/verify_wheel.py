#!/usr/bin/env python3
"""Independent verification of the Allen OpenScope running-wheel encoder voltage samples.

Re-derives everything from the cached download without wheel.py:
  * requires both cached asset listings to hold exactly the pinned session
    assets of sessions.tsv (path, size, blob, sha2-256);
  * re-walks each session's HDF5 metadata with its own navigation over the
    low-level reader (its own soft-link decoding) and requires
    attributes/dtype/shape/layout/filters/addresses to equal the pins and
    data_ranges.tsv;
  * re-checks the SHA-256 of every fetched span;
  * re-applies the value policy with a different method (struct.iter_unpack,
    math.isfinite/copysign, struct float32 round trip, and a lattice test that
    infers the ADC step of each file from its own distinct values, then checks
    every value against (v - min) / step and the common lattice phase);
  * re-applies the timestamp policy;
  * byte-compares every sample with its source span;
  * recomputes every index field and the summary, and checks the sample-file
    set and the manifest's sample_count / total_size_bytes /
    expected_aggregate_sha256.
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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64"
SERIES_ID = "running_wheel_encoder_signal_voltage_f64"
N = 28
BLOCK = 4096
F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
NOMINAL_STEP = 0.0012903775
NOMINAL_PHASE = 0.5622021
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def die(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def values_independent(raw: bytes) -> dict[str, object]:
    if not raw or len(raw) % 8:
        raise ValueError("span length")
    vals = [v for (v,) in struct.iter_unpack("<d", raw)]
    count = len(vals)
    for i, v in enumerate(vals):
        if not math.isfinite(v):
            raise ValueError(f"non-finite value at {i}")
        if math.copysign(1.0, v) < 0:
            raise ValueError(f"negative value {v!r} at {i}")
    lo, hi = min(vals), max(vals)
    if hi > 5.0:
        raise ValueError(f"max {hi} V")
    counts: dict[float, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    distinct = sorted(counts)
    if len(distinct) < 256:
        raise ValueError(f"{len(distinct)} distinct values")
    best = max(counts.values())
    top_value = min(v for v, n in counts.items() if n == best)
    if best > 0.80 * count:
        raise ValueError(f"top value share {best}/{count}")
    # Lattice, method 2: the ADC step of this file is its smallest gap between
    # distinct values; it must match the nominal step, every value must sit an
    # integer number of steps above the minimum, and the minimum must sit on
    # the common lattice phase.
    gap = min(b - a for a, b in zip(distinct, distinct[1:]))
    if abs(gap / NOMINAL_STEP - 1.0) > 1e-6:
        raise ValueError(f"inferred ADC step {gap!r} differs from {NOMINAL_STEP}")
    worst = max(abs((v - lo) / gap - round((v - lo) / gap)) for v in distinct)
    if worst > 1e-3:
        raise ValueError(f"value off the inferred lattice by {worst:.3g} steps")
    phase = math.fmod(lo / gap, 1.0)
    if abs(phase - NOMINAL_PHASE) > 1e-3:
        raise ValueError(f"lattice phase {phase:.6f} != {NOMINAL_PHASE}")
    code_min = int(math.floor(lo / NOMINAL_STEP))
    code_max = int(math.floor(hi / NOMINAL_STEP))
    f32 = sum(n for v, n in counts.items() if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    if f32 > 0.10 * count:
        raise ValueError(f"float32-exact share {f32}/{count}")
    repeats = wraps = 0
    for i in range(1, count):
        d = vals[i] - vals[i - 1]
        if d == 0.0:
            repeats += 1
        elif d > 2.5 or d < -2.5:
            wraps += 1
    return {
        "min": lo, "max": hi, "code_min": code_min, "code_max": code_max,
        "distinct_values": len(distinct), "top_value": top_value, "top_count": best,
        "float32_exact_values": f32, "repeated_consecutive_values": repeats, "wraps": wraps,
    }


def timestamps_independent(raw: bytes, rows: int) -> dict[str, object]:
    t = [v for (v,) in struct.iter_unpack("<d", raw)]
    if len(t) != rows or rows < 2:
        raise ValueError("timestamp count")
    if any(math.isnan(x) or math.isinf(x) for x in t):
        raise ValueError("non-finite timestamp")
    steps = [t[i + 1] - t[i] for i in range(rows - 1)]
    if any(not s > 0.0 for s in steps):
        raise ValueError("non-increasing timestamps")
    ordered = sorted(steps)
    median = ordered[(rows - 1) // 2]
    if median < 0.0160 or median > 0.0175:
        raise ValueError(f"median step {median}")
    return {"first_time_s": t[0], "last_time_s": t[-1], "median_step_s": median,
            "long_steps": len([s for s in steps if s > 0.025]), "max_step_s": ordered[-1]}


def heap_string(f: H.H5File, heap: int, offset: int) -> str:
    """NUL-terminated string at ``offset`` of a local heap (bounded 256-byte window)."""
    head = f.read(heap, 32)
    if head[:4] != b"HEAP":
        die(f"bad local heap at {heap}")
    size, data = struct.unpack_from("<Q", head, 8)[0], struct.unpack_from("<Q", head, 24)[0]
    if offset >= size:
        die("heap offset beyond local heap")
    window = f.read(data + offset, min(256, size - offset))
    if b"\0" not in window:
        die("unterminated heap string")
    return window.split(b"\0", 1)[0].decode("utf-8")


def symbol_entries(f: H.H5File, header: int) -> list[tuple[str, int, object]]:
    """(name, cache_type, value) of every entry of a symbol-table group.

    value is the object-header address for hard links and the target path
    (read from the local heap via the scratch-pad offset) for soft links
    (cache type 2).
    """
    if header == f.root_header:
        btree, heap = f.root_btree, f.root_heap
    else:
        tables = [p for kind, _, p in f.messages(header) if kind == H.MSG_SYMBOL_TABLE]
        if len(tables) != 1:
            die("group without exactly one symbol-table message")
        btree, heap = struct.unpack_from("<QQ", tables[0], 0)
    out: list[tuple[str, int, object]] = []

    def visit(node: int, depth: int) -> None:
        if depth > 8:
            die("group B-tree too deep")
        head = f.read(node, 24)
        if head[:4] != b"TREE" or head[4] != 0:
            die(f"bad group B-tree node at {node}")
        n = struct.unpack_from("<H", head, 6)[0]
        body = f.read(node + 24, 16 * n + 8)
        for i in range(n):
            child = struct.unpack_from("<Q", body, 16 * i + 8)[0]
            if head[5]:
                visit(child, depth + 1)
                continue
            snod = f.read(child, 8)
            if snod[:4] != b"SNOD":
                die(f"bad SNOD at {child}")
            cnt = struct.unpack_from("<H", snod, 6)[0]
            table = f.read(child + 8, 40 * cnt)
            for k in range(cnt):
                off, addr, ctype = struct.unpack_from("<QQI", table, 40 * k)
                name = heap_string(f, heap, off)
                if ctype == 2:
                    link = struct.unpack_from("<I", table, 40 * k + 24)[0]
                    out.append((name, 2, heap_string(f, heap, link)))
                else:
                    out.append((name, ctype, addr))

    visit(btree, 0)
    return out


def walk(store: H.BlockStore, size: int, series: str, rotation: str) -> dict[str, int]:
    f = H.H5File(store, size)
    root = {name: addr for name, ctype, addr in symbol_entries(f, f.root_header) if ctype != 2}
    if "acquisition" not in root:
        die("no /acquisition")
    acq = {name: (ctype, addr) for name, ctype, addr in symbol_entries(f, root["acquisition"])}
    if series not in acq or rotation not in acq or acq[series][0] == 2 or acq[rotation][0] == 2:
        die(f"/acquisition lacks {series}/{rotation}")
    group = acq[series][1]
    attrs = f.attributes(f.messages(group))
    if attrs.get("neurodata_type") != "TimeSeries" or attrs.get("description") != "no description":
        die(f"{series} attributes")
    members = {name: (ctype, value) for name, ctype, value in symbol_entries(f, group)}
    if sorted(members) != ["data", "timestamps"] or members["data"][0] == 2 or members["timestamps"][0] != 2:
        die(f"{series} members {members}")
    target = members["timestamps"][1]
    if target != f"/acquisition/{rotation}/timestamps":
        die(f"{series}/timestamps soft link -> {target!r}")
    data = f.dataset(members["data"][1])
    rot = {name: (ctype, value) for name, ctype, value in symbol_entries(f, acq[rotation][1])}
    if "timestamps" not in rot or rot["timestamps"][0] == 2:
        die(f"{rotation}/timestamps missing")
    ts = f.dataset(rot["timestamps"][1])
    for name, info in (("data", data), ("timestamps", ts)):
        dt = bytes(info["datatype"])
        if dt[:20] != F64LE or any(dt[20:]):
            die(f"{name} datatype {dt.hex()}")
        if info["layout_class"] != 1 or info["filters"]:
            die(f"{name} not contiguous/unfiltered")
    if len(data["shape"]) != 1 or tuple(ts["shape"]) != tuple(data["shape"]):
        die(f"shape {data['shape']} / {ts['shape']}")
    rows = data["shape"][0]
    if data["contiguous_size"] != 8 * rows or ts["contiguous_size"] != 8 * rows:
        die("contiguous sizes")
    da = data["attributes"]
    if (da.get("unit"), da.get("conversion"), da.get("offset"), da.get("resolution")) != ("V", 1.0, 0.0, -1.0):
        die(f"data attributes {da}")
    if ts["attributes"].get("unit") != "seconds":
        die("timestamps unit")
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
    if len(sessions) != N:
        die(f"sessions.tsv has {len(sessions)} rows")
    for ds, suffix in (("000253", "_ogen.nwb"), ("001191", "_ecephys.nwb")):
        listing = json.loads((dl / "metadata" / f"{ds}_assets.json").read_text(encoding="utf-8"))["results"]
        kept = sorted((r for r in listing if r["path"].endswith(suffix)), key=lambda r: r["path"])
        mine = [s for s in sessions if s["dandiset"] == ds]
        if len(kept) != len(mine) or len(mine) != 14:
            die(f"{ds}: {len(kept)} listed session files vs {len(mine)} pinned")
        for s, r in zip(mine, kept):
            if (r["asset_id"], r["path"], str(r["size"]), r["blob"]) != \
                    (s["asset_id"], s["path"], s["size_bytes"], s["blob_id"]):
                die(f"listing entry {r['path']} differs from sessions.tsv")
            if r["metadata"]["digest"]["dandi:sha2-256"] != s["sha256"]:
                die(f"listing sha2-256 of {r['path']} differs from sessions.tsv")

    ranges: dict[tuple[str, str], dict[str, str]] = {}
    with (dl / "data_ranges.tsv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            ranges[(row["asset_id"], row["kind"])] = row
    shas: dict[tuple[str, str], str] = {}
    with (dl / "range_sha256.tsv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            shas[(row["asset_id"], row["kind"])] = row["sha256"]
    if len(ranges) != 2 * N or set(ranges) != set(shas):
        die("data_ranges.tsv / range_sha256.tsv incomplete")

    index_rows = [json.loads(line) for line in
                  (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines()]
    if len(index_rows) != N:
        die(f"index has {len(index_rows)} rows, expected {N}")
    seen: set[str] = set()
    total_bytes = total_values = 0
    for s, row in zip(sessions, index_rows):
        aid, label = s["asset_id"], s["session_label"]
        size = int(s["size_bytes"])
        layout = walk(H.BlockStore(dl / "sessions" / aid / "meta", size, BLOCK), size,
                      s["series"], s["rotation_series"])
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
        if len(tsr) != 8 * layout["rows"] or hashlib.sha256(tsr).hexdigest() != shas[(aid, "timestamps")]:
            die(f"{label} timestamps span size/sha mismatch")
        try:
            stats = values_independent(raw)
            tstats = timestamps_independent(tsr, layout["rows"])
        except ValueError as exc:
            die(f"{label}: {exc}")
        name = f"{label}.bin"
        sample = (sample_dir / name).read_bytes()
        if sample != raw:
            die(f"{label} sample bytes differ from the stored float64 span")
        digest = hashlib.sha256(sample).hexdigest()
        if digest in seen:
            die(f"{label} duplicate sample")
        seen.add(digest)
        for key in REQUIRED:
            if key not in row:
                die(f"{label} index row lacks {key}")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(sample), "value_count": layout["rows"],
            "sha256": digest, "shape": [layout["rows"]], "unit": "V", "session_label": label,
            "dandiset": s["dandiset"], "dandiset_version": s["version"],
            "source_series": f"/acquisition/{s['series']}/data", "subject": s["subject"],
            "session_id": s["session_id"], "asset_id": aid, "order": int(s["order"]), **stats, **tstats,
        }
        for key, value in want.items():
            if row.get(key) != value:
                die(f"{label} index {key}={row.get(key)!r} != {value!r}")
        total_bytes += len(sample)
        total_values += layout["rows"]
        print(f"verified {label} n={layout['rows']} range={stats['min']:.4f}..{stats['max']:.4f} "
              f"distinct={stats['distinct_values']} top_share={stats['top_count'] / layout['rows']:.4f} "
              f"f32_share={stats['float32_exact_values'] / layout['rows']:.4f} wraps={stats['wraps']}")

    files = sorted(p.name for p in sample_dir.iterdir())
    if files != sorted(f"{s['session_label']}.bin" for s in sessions):
        die("sample directory content differs from the expected session set")
    aggregate = hashlib.sha256("".join(r["sha256"] for r in index_rows).encode("ascii")).hexdigest()
    ingest = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if (ingest["aggregate_sha256"], ingest["bytes"], ingest["samples"], ingest["values"]) != \
            (aggregate, total_bytes, N, total_values):
        die("ingest_stats.json disagrees")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [x for x in manifest["series"] if x["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        die("manifest must declare exactly the one signal-voltage series")
    if series[0]["sample_count"] != N or series[0]["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
            f"!= realized {N}/{total_bytes}")
    pinned = manifest["processing"].get("expected_aggregate_sha256", "")
    if pinned and pinned != aggregate:
        die(f"aggregate sha {aggregate} != manifest {pinned}")
    print(f"verify ok: {N} samples, {total_values} values, {total_bytes} bytes, aggregate {aggregate}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
