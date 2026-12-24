#!/usr/bin/env python3
"""Independent verifier for dandi_000217_findley_mouse_sniff_sensor_voltage_f64.

Re-derives everything from the downloaded NWB files with code paths separate
from sniff.py: its own sessions.tsv parse, whole-file SHA-256 against the
pinned DANDI sha2-256, its own path walk (H5File.resolve on the full dataset
path), struct.iter_unpack decoding, and a lattice test that infers each
session's ADC step from its smallest gap between distinct values (must equal
the pinned step to 1e-9 relative, every value an integer number of steps
above the session minimum, the minimum on the common phase). A file whose
whole sniff array equals an earlier file's is a copy and must be excluded and
listed under the first carrier's identical_copies. It recomputes
the exclusion decisions, then byte-compares every sample with its source span,
recomputes every index field, and checks the file set and the manifest counts.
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

sys.dont_write_bytecode = True  # never leave caches in the imported reader's recipe directory

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "datasets" / "dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64"
                       / "scripts"))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_000217_findley_mouse_sniff_sensor_voltage_f64"
SERIES_ID = "sniff_thermistor_voltage_f64"
F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
STEP = 0.0006362598384555
PHASE = 0.9741124168
INTERVAL = 0.00125
EDGE = 80_000
RAILS = (-2198, 5585)   # amplifier rail codes (-1.39788 V, +3.55413 V)


def die(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def walk(payload: bytes) -> tuple[int, int, float, str]:
    """Return (data address, N, rate attribute, starting_time unit) or raise ValueError."""
    f = H.H5File(payload, len(payload))
    acq = f.group_links(f.resolve("/acquisition"))
    if set(acq) != {"sniff_signal"}:
        raise ValueError(f"acquisition members {sorted(acq)}")
    if set(f.group_links(f.resolve("/acquisition/sniff_signal"))) != {"data", "starting_time"}:
        raise ValueError("sniff_signal members")
    info = f.dataset(f.resolve("/acquisition/sniff_signal/data"))
    dt = bytes(info["datatype"])
    if dt[:20] != F64LE or any(dt[20:]):
        raise ValueError(f"datatype {dt.hex()}")
    if len(info["shape"]) != 1 or info["layout_class"] != 1 or info["filters"]:
        raise ValueError("data not 1-D contiguous unfiltered")
    n = info["shape"][0]
    if info["contiguous_size"] != 8 * n or info["contiguous_address"] + 8 * n > len(payload):
        raise ValueError("data span")
    a = info["attributes"]
    if (a.get("unit"), a.get("conversion"), a.get("resolution"), a.get("offset", 0.0)) != ("V", 1.0, -1.0, 0.0):
        raise ValueError(f"data attributes {a}")
    st = f.dataset(f.resolve("/acquisition/sniff_signal/starting_time"))
    if st["shape"] != () or bytes(st["datatype"])[:20] != F64LE:
        raise ValueError("starting_time")
    return info["contiguous_address"], n, st["attributes"].get("rate"), st["attributes"].get("unit")


def policy(raw: bytes, rate, unit) -> tuple[str, dict]:
    values = [t[0] for t in struct.iter_unpack("<d", raw)]
    n = len(values)
    counts: dict[float, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    st = {"value_count": n, "distinct_values": len(counts)}
    if rate != INTERVAL or unit != "seconds":
        return "rate", st
    if n < 100_000:
        return "short", st
    if any(not math.isfinite(v) for v in counts):
        return "nonfinite", st
    distinct = sorted(counts)
    vmin, vmax = distinct[0], distinct[-1]
    step = min((b - a for a, b in zip(distinct, distinct[1:])), default=0.0)
    if step <= 0 or abs(step / STEP - 1) > 1e-9:
        return "lattice", st
    for v in distinct:
        q = (v - vmin) / step
        if abs(q - round(q)) > 1e-6:
            return "lattice", st
    p = vmin / STEP - PHASE
    if abs(p - round(p)) > 1e-6:
        return "lattice", st
    if not -10.0 < vmin <= vmax < 10.0:
        return "range", st
    top = max(counts.values())
    if len(counts) < 64 or top > 0.5 * n:
        return "degenerate", st
    f32 = sum(c for v, c in counts.items() if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    if f32 > 0.01 * n:
        return "f32", st
    # Rail saturation: codes counted from the session minimum in inferred steps.
    base = round(vmin / STEP - PHASE)
    at_rail = 0
    for v, c in counts.items():
        k = base + round((v - vmin) / step)
        if min(abs(k - RAILS[0]), abs(k - RAILS[1])) <= 8:
            at_rail += c
    if 20 * at_rail > n:
        return "rail", st
    st.update({"min": vmin, "max": vmax, "top_count": top, "float32_exact_values": f32,
               "rail_share": at_rail / n,
               "code_min": round(vmin / STEP - PHASE), "code_max": round(vmax / STEP - PHASE),
               "repeated_consecutive_values": sum(1 for i in range(1, n) if values[i] == values[i - 1])})
    return "", st


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root, recipe = Path(args.data_root), Path(args.recipe_dir)
    with open(recipe / "sessions.tsv", newline="") as fh:
        sessions = list(csv.DictReader(fh, delimiter="\t"))
    index = [json.loads(line) for line in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    by_label = {Path(r["sample_path"]).stem: r for r in index}
    if len(by_label) != len(index):
        die("duplicate sample paths in index")
    build_excluded = {e["label"] for e in stats["excluded"]}
    kept, seen, carriers = [], set(), {}
    copies: dict[str, list[dict]] = {}
    for row in sessions:
        path = root / "downloads" / DATASET_ID / "sessions" / f"{row['label']}.nwb"
        payload = path.read_bytes()
        if len(payload) != int(row["size_bytes"]) or hashlib.sha256(payload).hexdigest() != row["sha256"]:
            die(f"{path.name}: size/sha256 differ from the pinned DANDI digest")
        try:
            address, n, rate, unit = walk(payload)
        except ValueError as exc:
            die(f"{path.name}: {exc}")
        raw = payload[address: address + 8 * n]
        whole = hashlib.sha256(raw).hexdigest()
        if whole in carriers:
            copies.setdefault(carriers[whole], []).append(row)
            reason, st = "identical copy", {}
        else:
            carriers[whole] = row["label"]
            reason, st = policy(raw, rate, unit)
        if not reason:
            keys = {hashlib.sha256(raw).hexdigest(), hashlib.sha256(raw[:EDGE]).hexdigest(),
                    hashlib.sha256(raw[-EDGE:]).hexdigest()}
            if keys & seen:
                reason = "duplicate"
            else:
                seen |= keys
        if bool(reason) != (row["label"] in build_excluded):
            die(f"{row['label']}: verifier says {reason or 'keep'}, build says "
                f"{'excluded' if row['label'] in build_excluded else 'kept'}")
        if reason:
            if row["label"] in by_label:
                die(f"{row['label']}: excluded session present in index")
            print(f"{row['label']}: excluded ({reason})")
            continue
        rec = by_label.get(row["label"])
        if rec is None:
            die(f"{row['label']}: missing from index")
        sample = root / rec["sample_path"]
        if sample.read_bytes() != raw:
            die(f"{sample.name}: bytes differ from the source span")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": 8 * n, "value_count": n, "asset_id": row["asset_id"],
                "source_path": row["path"], "sample_interval_s": INTERVAL,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{row['label']}.bin"}
        want.update({k: st[k] for k in ("distinct_values", "min", "max", "top_count", "float32_exact_values",
                                        "code_min", "code_max", "repeated_consecutive_values", "rail_share")})
        for key, value in want.items():
            if rec.get(key) != value:
                die(f"{row['label']}: index {key}={rec.get(key)!r} != {value!r}")
        kept.append((row, rec))
        print(f"{row['label']}: ok N={n} distinct={st['distinct_values']} {st['min']:.6f}..{st['max']:.6f} V")
    for row, rec in kept:
        want_copies = copies.get(row["label"], [])
        if (rec.get("identical_copies"), rec.get("identical_copy_asset_ids")) != \
                ([c["label"] for c in want_copies], [c["asset_id"] for c in want_copies]):
            die(f"{row['label']}: identical_copies {rec.get('identical_copies')} != "
                f"{[c['label'] for c in want_copies]}")
    n_copies = sum(len(v) for v in copies.values())
    kept = [rec for _, rec in kept]
    if len(kept) != len(index):
        die(f"index has {len(index)} rows, verifier kept {len(kept)}")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in kept):
        die("sample directory does not match the index")
    count, size = len(kept), sum(r["sample_size_bytes"] for r in kept)
    if size > 1_000_000_000:
        die(f"primary bytes {size} exceed 1 GB")
    values = sorted(r["value_count"] for r in kept)
    if values[len(values) // 2] < 1000:
        die("median sample below 1000 values")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        die("manifest must declare exactly the one sniff series")
    if (series[0]["sample_count"], series[0]["total_size_bytes"]) != (count, size):
        die(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/"
            f"{series[0]['total_size_bytes']} != realized {count}/{size}")
    print(f"verify ok: {count} samples, {sum(values)} values, {size} bytes, "
          f"{len(sessions) - count} excluded of {len(sessions)} ({n_copies} identical copies)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
