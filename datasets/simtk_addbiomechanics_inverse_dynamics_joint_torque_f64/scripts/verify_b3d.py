#!/usr/bin/env python3
"""Independent verifier for the AddBiomechanics DYNAMICS-pass recipe.

Re-inflates every pinned member from its local ZIP range, re-parses the B3D
container with a separate protobuf decoder (decode-to-dict, not the builder's
streaming walker), re-applies the trial selection policy, re-derives every
expected sample and checks the written files byte-for-byte, the index rows,
the manifest totals, finiteness, and non-degeneracy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zlib
from array import array

DATASET_ID = "simtk_addbiomechanics_inverse_dynamics_joint_torque_f64"
PRIMARY = {
    "addb_dynamics_pos_f64": 1,
    "addb_dynamics_tau_f64": 4,
}
# Every DYNAMICS pass frame must carry fields 1-4 (pos, vel, acc, tau) as one
# packed run of 23 doubles each; vel/acc are not emitted (finite differences of pos).
CHECKED = (1, 2, 3, 4)
NDOF = 23
REQUIRED_INDEX_FIELDS = (
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
    "element_size_bytes", "sample_size_bytes", "value_count",
)


class Fail(Exception):
    pass


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise Fail(msg)


def read_varint(buf: memoryview, pos: int) -> tuple[int, int]:
    shift = 0
    value = 0
    while True:
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        check(shift < 70, "varint overflow")


def decode(buf: memoryview) -> dict[int, list]:
    """Decode one protobuf message into {field: [values]} (bytes views for LEN)."""
    fields: dict[int, list] = {}
    pos = 0
    n = len(buf)
    while pos < n:
        key, pos = read_varint(buf, pos)
        wire = key & 7
        if wire == 0:
            val, pos = read_varint(buf, pos)
        elif wire == 1:
            val = buf[pos:pos + 8]
            pos += 8
        elif wire == 5:
            val = buf[pos:pos + 4]
            pos += 4
        elif wire == 2:
            ln, pos = read_varint(buf, pos)
            val = buf[pos:pos + ln]
            pos += ln
        else:
            raise Fail(f"wire type {wire}")
        check(pos <= n, "field overruns message")
        fields.setdefault(key >> 3, []).append((wire, val))
    check(pos == n, "message length mismatch")
    return fields


def scalar(fields: dict, f: int, default=0):
    vals = [v for w, v in fields.get(f, []) if w == 0]
    return vals[-1] if vals else default


def varints_of(fields: dict, f: int) -> list[int]:
    out: list[int] = []
    for w, v in fields.get(f, []):
        if w == 0:
            out.append(v)
        else:
            p = 0
            while p < len(v):
                x, p = read_varint(v, p)
                out.append(x)
    return out


def expected_for_member(path: str, name: str, crc_hex: str, cs: int, us: int, doff: int):
    raw = open(path, "rb").read()
    check(len(raw) == doff + cs and raw[:4] == b"PK\x03\x04", f"{name}: bad local range")
    body = zlib.decompress(raw[doff:], -15)
    check(len(body) == us and zlib.crc32(body) & 0xFFFFFFFF == int(crc_hex, 16), f"{name}: CRC/size")
    mv = memoryview(body)
    hlen = int.from_bytes(body[:8], "little", signed=True)
    hdr = decode(mv[8:8 + hlen])
    check(scalar(hdr, 1) == NDOF, f"{name}: num_dofs != 23")
    raw_size, pass_size = scalar(hdr, 3), scalar(hdr, 4)
    trials = [decode(v) for w, v in hdr.get(9, [])]
    strides = []
    for t in trials:
        ptypes = [scalar(decode(v), 1) for w, v in t.get(5, [])]
        strides.append((scalar(t, 3), raw_size + len(ptypes) * pass_size, ptypes))
    check(8 + hlen + sum(T * s for T, s, _ in strides) == len(body), f"{name}: body/stride mismatch")
    split, _, study_dir, subject, _ = name.split("/")
    study = study_dir.replace("_Formatted_No_Arm", "")
    base = 8 + hlen
    out = []
    for ti, (t, (T, stride, ptypes)) in enumerate(zip(trials, strides)):
        start = base
        base += T * stride
        dyn = [i for i, p in enumerate(ptypes) if p == 1]
        check(len(dyn) <= 1, f"{name} trial {ti}: several dynamics passes")
        mgr = varints_of(t, 2)
        if not dyn or T == 0:
            continue
        check(len(mgr) == T, f"{name} trial {ti}: missing_GRF_reason length")
        if any(r != 0 for r in mgr):
            continue  # policy: every frame must have missing_GRF_reason == notMissingGRF
        cols = {f: bytearray() for f in CHECKED}
        for fr in range(T):
            a = start + fr * stride + raw_size + dyn[0] * pass_size
            frame = decode(mv[a:a + pass_size])
            for f in CHECKED:
                entries = frame.get(f, [])
                check(len(entries) == 1 and entries[0][0] == 2 and len(entries[0][1]) == 8 * NDOF,
                      f"{name} trial {ti} frame {fr}: field {f} malformed")
                cols[f] += entries[0][1]
        finite = all(all(map(math.isfinite, array("d", bytes(c)))) for c in cols.values())
        if not finite:
            continue
        tname = bytes(next((v for w, v in t.get(1, []) if w == 2), b"")).decode("utf-8")
        dt_raw = next((v for w, v in t.get(4, []) if w == 1), None)
        check(dt_raw is not None, f"{name} trial {ti}: no timestep")
        out.append({
            "member": name, "ti": ti, "T": T, "dt": struct.unpack("<d", dt_raw)[0], "study": study,
            "split": split, "subject": subject, "trial_name": tname, "mgr": bytes(mgr),
            "cols": {f: bytes(c) for f, c in cols.items()}, "valid": mgr.count(0),
        })
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--members", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--expected", required=True)
    ap.add_argument("--skip-manifest-totals", action="store_true")
    args = ap.parse_args()
    data = args.data_dir
    index_path = os.path.join(data, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(index_path, encoding="utf-8")]
    by_key: dict[tuple, dict] = {}
    for r in rows:
        for k in REQUIRED_INDEX_FIELDS:
            check(k in r, f"index row missing {k}: {r.get('sample_path')}")
        check(r["dataset_id"] == DATASET_ID, "dataset_id mismatch")
        key = (r["series_id"], r["source_member"], r["trial_index"])
        check(key not in by_key, f"duplicate index row {key}")
        by_key[key] = r

    members = [line.rstrip("\n").split("\t") for line in open(args.members, encoding="utf-8")][1:]
    seen = set()
    n_trials = 0
    for name, crc_hex, cs, us, _s, _e, doff in sorted(members):
        path = os.path.join(data, "downloads", DATASET_ID, "members", name.replace("/", "__") + ".zipr")
        for t in expected_for_member(path, name, crc_hex, int(cs), int(us), int(doff)):
            n_trials += 1
            for series, f in PRIMARY.items():
                key = (series, name, t["ti"])
                check(key in by_key, f"missing sample {key}")
                r = by_key[key]
                seen.add(key)
                blob = t["cols"][f]
                actual = open(os.path.join(data, r["sample_path"]), "rb").read()
                check(actual == blob, f"byte mismatch {r['sample_path']}")
                check(r["sample_size_bytes"] == len(actual), f"size mismatch {r['sample_path']}")
                check(r["frames"] == t["T"] and r["shape"] == [t["T"], NDOF], f"shape {r['sample_path']}")
                check(r["trial_timestep_s"] == t["dt"] and r["grf_valid_frames"] == t["valid"],
                      f"trial metadata {r['sample_path']}")
                check(r["sha256"] == hashlib.sha256(actual).hexdigest(), f"sha256 {r['sample_path']}")
                vals = array("d", actual)
                check(r["numeric_kind"] == "float" and r["bit_width"] == 64 and r["element_size_bytes"] == 8
                      and r["endianness"] == "little" and r["value_count"] == len(vals) == t["T"] * NDOF,
                      f"dtype/count {r['sample_path']}")
                check(r["role"] == "primary", "primary role")
                check(all(map(math.isfinite, vals)), f"non-finite {r['sample_path']}")
                check(r["min"] == min(vals) and r["max"] == max(vals), f"min/max {r['sample_path']}")
                check(len(set(vals)) > 1, f"constant sample {r['sample_path']}")
    check(seen == set(by_key), f"{len(set(by_key) - seen)} index rows not re-derived")
    pinned = {(m, int(ti)) for m, ti, *_ in
              (line.rstrip("\n").split("\t") for line in list(open(args.expected, encoding="utf-8"))[1:])}
    derived = {(k[1], k[2]) for k in seen}
    check(pinned == derived, f"re-derived trials differ from expected_trials.tsv "
          f"(missing {len(pinned - derived)}, extra {len(derived - pinned)})")

    # Series-level degeneracy and totals.
    totals: dict[str, list[int]] = {}
    for r in rows:
        t = totals.setdefault(r["series_id"], [0, 0, 0])
        t[0] += 1
        t[1] += r["sample_size_bytes"]
        t[2] += r["value_count"]
    for series in PRIMARY:
        check(series in totals and totals[series][0] >= 5, f"{series}: too few samples")
        sizes = sorted(r["value_count"] for r in rows if r["series_id"] == series)
        median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
        check(median >= 1000, f"{series}: median sample {median} values < 1000")
        # per-DOF column must vary somewhere in the series
        lo = [math.inf] * NDOF
        hi = [-math.inf] * NDOF
        for r in rows:
            if r["series_id"] != series:
                continue
            vals = array("d", open(os.path.join(data, r["sample_path"]), "rb").read())
            for j in range(NDOF):
                col = vals[j::NDOF]
                lo[j] = min(lo[j], min(col))
                hi[j] = max(hi[j], max(col))
        flat = [j for j in range(NDOF) if lo[j] == hi[j]]
        check(len(flat) < NDOF // 2, f"{series}: {len(flat)} constant DOF columns")
        print(f"series {series}: samples={totals[series][0]} bytes={totals[series][1]} "
              f"values={totals[series][2]} median_values={median} constant_dofs={flat}")
    if not args.skip_manifest_totals:
        man = tomllib.load(open(args.manifest, "rb"))
        declared = {s["id"]: s for s in man["series"]}
        check(set(declared) == set(totals), f"manifest series {sorted(declared)} != output {sorted(totals)}")
        for sid, (count, size, _vals) in totals.items():
            check(declared[sid]["sample_count"] == count, f"{sid}: manifest sample_count {declared[sid]['sample_count']} != {count}")
            check(declared[sid]["total_size_bytes"] == size, f"{sid}: manifest total_size_bytes {declared[sid]['total_size_bytes']} != {size}")
    print(f"verify_ok trials={n_trials} index_rows={len(rows)}")


if __name__ == "__main__":
    try:
        main()
    except Fail as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
