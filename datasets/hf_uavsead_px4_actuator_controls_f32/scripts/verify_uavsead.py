#!/usr/bin/env python3
"""Independent verifier for hf_uavsead_px4_actuator_controls_f32.

Does not import the build module. Re-hashes every pinned .ulg, re-decodes the
actuator_controls control[0..3] stream with its own ULog walker, re-applies the
same keep/reject policy, and checks that the samples, index, and manifest
match byte-for-byte and count-for-count.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_uavsead_px4_actuator_controls_f32"
SERIES = ["px4_actuator_roll_torque_f32", "px4_actuator_pitch_torque_f32",
          "px4_actuator_yaw_torque_f32", "px4_actuator_thrust_f32"]
SIZES = {"int8_t": 1, "uint8_t": 1, "bool": 1, "char": 1, "int16_t": 2, "uint16_t": 2,
         "int32_t": 4, "uint32_t": 4, "float": 4, "int64_t": 8, "uint64_t": 8, "double": 8}
FIELD_RE = re.compile(r"\s*([A-Za-z0-9_]+)(?:\[(\d+)\])?\s+([A-Za-z0-9_]+)\s*")
VALID_TYPES = b"FIMPQABDLCOSR"
MAX_MEDIAN_STEP_US = 10000   # reject < 100 Hz (low-rate logger profile)
THRUST_FLOOR = 0.01          # reject disarmed logs whose thrust never reaches 0.01


def type_bytes(t: str, fmts: dict) -> int:
    if t in SIZES:
        return SIZES[t]
    total = 0
    for part in fmts[t].split(";"):
        if part.strip():
            m = FIELD_RE.fullmatch(part)
            total += type_bytes(m.group(1), fmts) * int(m.group(2) or 1)
    return total


def offset_of(fmt: str, fmts: dict, field: str, typ: str) -> int:
    off = 0
    for part in fmt.split(";"):
        if not part.strip():
            continue
        m = FIELD_RE.fullmatch(part)
        if not m:
            raise ValueError(f"bad field {part!r}")
        t, n, name = m.group(1), int(m.group(2) or 1), m.group(3)
        if name == field:
            if t != typ or m.group(2):
                raise ValueError(f"bad {field} field")
            return off
        off += type_bytes(t, fmts) * n
    raise ValueError(f"no {field} field")


def control_at(fmt: str, fmts: dict) -> int:
    off = 0
    for part in fmt.split(";"):
        if not part.strip():
            continue
        m = FIELD_RE.fullmatch(part)
        if not m:
            raise ValueError(f"bad field {part!r}")
        t, n, name = m.group(1), int(m.group(2) or 1), m.group(3)
        if name == "control":
            if t != "float" or n < 4:
                raise ValueError("bad control field")
            return off
        off += type_bytes(t, fmts) * n
    raise ValueError("no control field")


def walk(blob: bytes):
    """Return (topic, n_records, list-of-4 channel bytes, parsed_bytes)."""
    if not blob.startswith(b"ULog\x01\x12\x35"):
        raise ValueError("magic")
    mv = memoryview(blob)
    fmts: dict[str, str] = {}
    want: dict[int, int] = {}
    topic = None
    out = [[], [], [], []]
    stamps = []
    i = 16
    n = len(blob)
    while i + 3 <= n:
        ln = blob[i] | (blob[i + 1] << 8)
        ty = blob[i + 2]
        if ty not in VALID_TYPES or i + 3 + ln > n:
            break
        j = i + 3
        if ty == 0x44:
            mid = blob[j] | (blob[j + 1] << 8)
            offs = want.get(mid)
            if offs is not None:
                off, toff = offs
                a, b, c, d = struct.unpack_from("<4f", mv, j + 2 + off)
                out[0].append(a); out[1].append(b); out[2].append(c); out[3].append(d)
                stamps.append(struct.unpack_from("<Q", mv, j + 2 + toff)[0])
        elif ty == 0x46:
            name, f = bytes(mv[j:j + ln]).decode("ascii").split(":", 1)
            fmts[name] = f
        elif ty == 0x41:
            name = bytes(mv[j + 3:j + ln]).decode("ascii")
            if blob[j] == 0 and name in ("actuator_controls_0", "actuator_controls"):
                if topic is not None and topic != name:
                    raise ValueError("mixed topics")
                topic = name
                want[blob[j + 1] | (blob[j + 2] << 8)] = (control_at(fmts[name], fmts),
                                                          offset_of(fmts[name], fmts, "timestamp", "uint64_t"))
        elif ty == 0x52:
            want.pop(blob[j] | (blob[j + 1] << 8), None)
        i = j + ln
    chans = [struct.pack(f"<{len(c)}f", *c) for c in out]
    steps = sorted(y - x for x, y in zip(stamps, stamps[1:]))
    med_step = (steps[len(steps) // 2] + steps[(len(steps) - 1) // 2]) / 2 if steps else None
    return topic, len(out[0]), chans, i, out, med_step


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.repo_root) / args.data_dir
    errors: list[str] = []

    sources = []
    with open(args.sources) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                sources.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    if len(sources) != 400:
        errors.append(f"expected 400 pinned sources, got {len(sources)}")

    index_rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    by_path = {r["sample_path"]: r for r in index_rows}
    if len(by_path) != len(index_rows):
        errors.append("duplicate sample_path in index")

    expected_paths = set()
    kept = 0
    rejected: dict[str, int] = {}
    digests: set[str] = set()
    per_series = {s: [] for s in SERIES}
    kept_steps: list[float] = []
    for src in sources:
        f = root / "downloads" / DATASET_ID / "ulg" / src["repo_path"][len("ulg_files/"):]
        blob = f.read_bytes()
        if len(blob) != int(src["size_bytes"]) or hashlib.sha256(blob).hexdigest() != src["sha256"]:
            errors.append(f"source identity mismatch {src['repo_path']}")
            continue
        try:
            topic, nrec, chans, parsed, vals, med_step = walk(blob)
        except (ValueError, KeyError, UnicodeDecodeError, struct.error) as exc:
            rejected["decode_error"] = rejected.get("decode_error", 0) + 1
            continue
        reason = None
        if topic is None:
            reason = "no_actuator_controls_topic"
        elif nrec < 1000:
            reason = "too_few_records"
        elif parsed < 0.90 * len(blob):
            reason = "corrupt_stream"
        elif med_step > MAX_MEDIAN_STEP_US:
            reason = "low_rate_logging"
        else:
            for v, raw in zip(vals, chans):
                if any(not math.isfinite(x) for x in v):
                    reason = "non_finite_values"
                    break
                first = raw[:4]
                if all(raw[k:k + 4] == first for k in range(4, len(raw), 4)):
                    reason = "constant_channel"
                    break
        if reason is None and not max(vals[3]) >= THRUST_FLOOR:
            reason = "no_positive_thrust"
        if reason is None:
            dg = hashlib.sha256(b"".join(chans)).hexdigest()
            if dg in digests:
                reason = "duplicate_controls_of"
            digests.add(dg)
        if reason:
            rejected[reason] = rejected.get(reason, 0) + 1
            continue
        kept += 1
        if not med_step <= MAX_MEDIAN_STEP_US:
            errors.append(f"{src['flight_key']}: kept flight median step {med_step} us > {MAX_MEDIAN_STEP_US}")
        kept_steps.append(med_step)
        for sid, raw, v in zip(SERIES, chans, vals):
            rel = f"samples/{DATASET_ID}/{sid}/{src['flight_key']}.f32"
            expected_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                errors.append(f"missing index row {rel}")
                continue
            p = root / rel
            data = p.read_bytes() if p.exists() else b""
            if data != raw:
                errors.append(f"sample bytes differ from re-decode {rel}")
            checks = {
                "dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "float", "bit_width": 32,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(raw), "value_count": len(v),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "median_interval_us": med_step,
            }
            for k, want in checks.items():
                if row.get(k) != want:
                    errors.append(f"{rel}: index {k}={row.get(k)!r} expected {want!r}")
            stored = [struct.unpack("<f", struct.pack("<f", x))[0] for x in v]
            if row.get("min") != min(stored) or row.get("max") != max(stored):
                errors.append(f"{rel}: index min/max mismatch")
            per_series[sid].append(len(raw))
    extra = set(by_path) - expected_paths
    if extra:
        errors.append(f"{len(extra)} index rows not re-derived, e.g. {sorted(extra)[:3]}")
    for sid in SERIES:
        on_disk = {f"samples/{DATASET_ID}/{sid}/{p.name}" for p in (root / "samples" / DATASET_ID / sid).glob("*")}
        stray = on_disk - expected_paths
        if stray:
            errors.append(f"{sid}: {len(stray)} stray sample files")

    manifest = tomllib.loads(Path(args.manifest).read_text())
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid in SERIES:
        sizes = sorted(per_series[sid])
        ms = mseries.get(sid)
        if ms is None:
            errors.append(f"manifest lacks series {sid}")
            continue
        if ms["sample_count"] != len(sizes) or ms["total_size_bytes"] != sum(sizes):
            errors.append(f"{sid}: manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']}"
                          f" != realized {len(sizes)}/{sum(sizes)}")
        if sizes:
            med = (sizes[len(sizes) // 2] + sizes[(len(sizes) - 1) // 2]) / 2 / 4
            if med < 1000:
                errors.append(f"{sid}: median {med} values < 1000")
    if kept < 20:
        errors.append(f"only {kept} kept flights")

    summary = {"sources": len(sources), "kept_flights": kept, "rejected": rejected,
               "series": {s: {"samples": len(per_series[s]), "bytes": sum(per_series[s])} for s in SERIES},
               "errors": len(errors)}
    if kept_steps:
        summary["kept_median_interval_us"] = {"min": min(kept_steps), "max": max(kept_steps)}
        summary["kept_rate_hz"] = {"min": round(1e6 / max(kept_steps), 2), "max": round(1e6 / min(kept_steps), 2)}
    print(json.dumps(summary, indent=1, sort_keys=True))
    for e in errors[:50]:
        print("ERROR", e)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
