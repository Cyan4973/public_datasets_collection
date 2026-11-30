#!/usr/bin/env python3
"""Independent verification of the CORSS X-band TAU_01KM f64 samples.

usage: verify.py <recipe_dir> <data_root>

Does not import corss.py. Re-parses each label for the column byte offsets,
re-decodes every table by fixed-width slicing (START_BYTE/BYTES from the
label, not the comma split used by build.py), re-packs the two columns as
little-endian float64 and byte-compares them with the samples; checks the
table MD5s, the selection rule against all 100 X-band labels, the index, the
manifest totals, and rejects degenerate samples.
"""

import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from collections import Counter
from datetime import datetime
from pathlib import Path

DATASET_ID = "pds_rings_corss_xband_ring_occultation_profile_f64"
COLUMN_FOR_SERIES = {
    "normal_optical_depth_f64": "NORMAL OPTICAL DEPTH",
    "phase_shift_deg_f64": "PHASE SHIFT",
}
VALUE_BOUNDS = {
    "normal_optical_depth_f64": (-5.0, 20.0),
    "phase_shift_deg_f64": (-180.0, 180.0),
}
MIN_DISTINCT = 1000
MAX_DOMINANT_FRACTION = 0.5
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]

errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"ERROR {msg}", flush=True)


def kw(text: str, key: str) -> str:
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*\"?([^\"\n<]*)", text, re.M)
    if not m:
        raise ValueError(f"missing {key}")
    return m.group(1).strip()


def label_info(path: Path) -> dict:
    text = path.read_text(encoding="ascii")
    cols = {}
    for block in re.split(r"\bOBJECT\s*=\s*COLUMN\b", text)[1:]:
        name = kw(block, "NAME")
        cols[name] = (int(kw(block, "START_BYTE")), int(kw(block, "BYTES")))
    return {
        "rows": int(kw(text, "ROWS")),
        "record_bytes": int(kw(text, "RECORD_BYTES")),
        "band": kw(text, "BAND_NAME"),
        "res": kw(text, "RADIAL_RESOLUTION"),
        "rev": int(kw(text, "REVOLUTION_NUMBER")),
        "dsn": int(kw(text, "DSN_STATION_NUMBER")),
        "dir": kw(text, "RING_PROFILE_DIRECTION"),
        "t0": datetime.strptime(kw(text, "RING_EVENT_START_TIME"), "%Y-%jT%H:%M:%S.%f"),
        "t1": datetime.strptime(kw(text, "RING_EVENT_STOP_TIME"), "%Y-%jT%H:%M:%S.%f"),
        "hdo": float(kw(text, "HIGHEST_DETECTABLE_OPACITY")),
        "rmin": float(kw(text, "MINIMUM_SAMPLING_PARAMETER")),
        "obs": kw(text, "RING_OBSERVATION_ID"),
        "cols": cols,
    }


def check_selection(pinned: list[dict], label_dir: Path) -> None:
    labels = {p.name: label_info(p) for p in sorted(label_dir.glob("*_TAU_01KM.LBL"))}
    xl = {k: v for k, v in labels.items() if v["band"] == "X" and v["res"] == "1"}
    if len(xl) != 100:
        err(f"expected 100 X-band TAU_01KM labels, found {len(xl)}")
    covered: Counter = Counter()
    for src in pinned:
        me = labels[Path(src["lbl_url"]).name]
        # Transitive overlap closure within the same Rev and direction.
        group = {me["obs"]}
        lo, hi = me["t0"], me["t1"]
        changed = True
        while changed:
            changed = False
            for v in xl.values():
                if v["obs"] in group or v["rev"] != me["rev"] or v["dir"] != me["dir"]:
                    continue
                if v["t0"] < hi and lo < v["t1"]:
                    group.add(v["obs"])
                    lo, hi = min(lo, v["t0"]), max(hi, v["t1"])
                    changed = True
        members = [v for v in xl.values() if v["obs"] in group]
        best = sorted(members, key=lambda v: (-v["hdo"], -v["rows"], v["dsn"]))[0]
        if best["obs"] != me["obs"]:
            err(f"selection: {me['obs']} is not the best-SNR station of its event (best {best['obs']})")
        covered.update(v["obs"] for v in members)
    if set(covered) != {v["obs"] for v in xl.values()} or any(c != 1 for c in covered.values()):
        err("selection: events do not partition the 100 X-band products exactly once")


def main() -> int:
    recipe_dir, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    with (recipe_dir / "sources.tsv").open(newline="", encoding="ascii") as fh:
        pinned = list(csv.DictReader(fh, delimiter="\t"))
    dl = data_root / "downloads" / DATASET_ID
    check_selection(pinned, dl / "labels")

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text(encoding="ascii").splitlines() if line.strip()]
    by_path = {}
    for row in index:
        for key in INDEX_KEYS:
            if key not in row:
                err(f"index row missing {key}: {row.get('sample_path')}")
        if row["dataset_id"] != DATASET_ID or row["numeric_kind"] != "float" or row["bit_width"] != 64 or row["endianness"] != "little" or row["element_size_bytes"] != 8 or row.get("float_format") != "ieee754":
            err(f"index row has wrong typing: {row['sample_path']}")
        by_path[row["sample_path"]] = row
    if len(by_path) != len(index):
        err("duplicate sample_path in index")

    seen_hashes = set()
    totals = {sid: [0, 0] for sid in COLUMN_FOR_SERIES}
    for src in pinned:
        product = src["product_id"]
        tab = dl / "tab" / Path(src["tab_url"]).name
        info = label_info(dl / "labels" / Path(src["lbl_url"]).name)
        raw = tab.read_bytes()
        if hashlib.md5(raw).hexdigest() != src["tab_md5"]:
            err(f"{tab.name}: MD5 mismatch")
        n = info["rows"]
        if len(raw) != n * info["record_bytes"] or info["record_bytes"] != 180:
            err(f"{tab.name}: size {len(raw)} != ROWS x RECORD_BYTES")
            continue
        for sid, colname in COLUMN_FOR_SERIES.items():
            start, width = info["cols"][colname]
            s0 = start - 1
            vals = [float(raw[i * 180 + s0 : i * 180 + s0 + width]) for i in range(n)]
            packed = struct.pack(f"<{n}d", *vals)
            rel = f"samples/{DATASET_ID}/{sid}/{product}.f64"
            sample = data_root / rel
            data = sample.read_bytes()
            if data != packed:
                err(f"{rel}: bytes differ from independent fixed-width decode")
            row = by_path.pop(rel, None)
            if row is None:
                err(f"{rel}: not in index")
                continue
            stored = struct.unpack(f"<{len(data) // 8}d", data)
            if row["value_count"] != n or row["sample_size_bytes"] != len(data) or len(data) != n * 8:
                err(f"{rel}: index value_count/size mismatch")
            if row["min"] != min(stored) or row["max"] != max(stored):
                err(f"{rel}: index min/max do not match stored values")
            if row.get("sha256") != hashlib.sha256(data).hexdigest():
                err(f"{rel}: index sha256 mismatch")
            lo, hi = VALUE_BOUNDS[sid]
            if min(stored) < lo or max(stored) > hi:
                err(f"{rel}: values outside [{lo}, {hi}]: {min(stored)} .. {max(stored)}")
            counts = Counter(stored)
            top = counts.most_common(1)[0][1] / n
            if len(counts) < MIN_DISTINCT or top > MAX_DOMINANT_FRACTION:
                err(f"{rel}: degenerate (distinct={len(counts)}, dominant fraction={top:.3f})")
            digest = hashlib.sha256(data).hexdigest()
            if digest in seen_hashes:
                err(f"{rel}: duplicate sample content")
            seen_hashes.add(digest)
            totals[sid][0] += 1
            totals[sid][1] += len(data)
        print(f"verified {product} rows={n}", flush=True)
    if by_path:
        err(f"index has {len(by_path)} rows without a pinned source: {sorted(by_path)[:3]}")

    series = {s["id"]: s for s in manifest["series"]}
    for sid, (count, size) in totals.items():
        s = series.get(sid)
        if s is None:
            err(f"manifest lacks series {sid}")
            continue
        if s["sample_count"] != count or s["total_size_bytes"] != size:
            err(f"manifest {sid}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {count}/{size}")
    print(json.dumps({sid: {"samples": c, "bytes": b} for sid, (c, b) in totals.items()}))
    if errors:
        print(f"verify FAILED with {len(errors)} errors", flush=True)
        return 1
    print("verify OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
