#!/usr/bin/env python3
"""Build AddBiomechanics DYNAMICS-pass trial tensors from local ZIP ranges.

For every pinned No_Arm subject member (raw ZIP local header + DEFLATE stream
under downloads/<id>/members/), inflate in memory, check CRC32, parse the B3D
container (int64 header length, protobuf SubjectOnDiskHeader, fixed-stride
frames) and emit, for each kept trial, two row-major [T, 23] little-endian
float64 tensors copied byte-for-byte from the DYNAMICS processing-pass frame
fields pos (1) and tau (4). Fields vel (2) and acc (3) are structurally
checked but not emitted: they are exact finite differences of pos
(vel[t] == (pos[t]-pos[t-1])/dt bit-exactly; acc is the forward difference of
vel), i.e. derived duplicate views.

Trial selection (trial_policy; verify_b3d.py applies the same rules with its
own code):
  * the trial's processing_pass_header list holds exactly one pass whose type
    enum is 1 (dynamics); its list position selects the pass frame;
  * every frame of the trial has missing_GRF_reason == 0 (notMissingGRF), so
    the inverse dynamics used measured, reviewed ground reaction forces on the
    whole trial (on flagged frames the pelvis residual absorbs body weight and
    tau changes regime);
  * every pos/vel/acc/tau value of the trial is finite.
Structural surprises (num_dofs != 23, wrong packed lengths, stride/body
mismatch, missing fields, several dynamics passes) are fatal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import struct
import sys
import zlib
from array import array

DATASET_ID = "simtk_addbiomechanics_inverse_dynamics_joint_torque_f64"
NUM_DOFS = 23
DYNAMICS = 1
# Fields checked structurally (each must be one packed run of 23 doubles).
CHECKED_FIELDS = (1, 2, 3, 4)
# Fields emitted as primary series (vel=2 and acc=3 are finite differences of pos).
FIELD_SERIES = {
    1: "addb_dynamics_pos_f64",
    4: "addb_dynamics_tau_f64",
}
DOF_NAMES = [
    "pelvis_tilt", "pelvis_list", "pelvis_rotation", "pelvis_tx", "pelvis_ty", "pelvis_tz",
    "hip_flexion_r", "hip_adduction_r", "hip_rotation_r", "knee_angle_r", "ankle_angle_r",
    "subtalar_angle_r", "mtp_angle_r", "hip_flexion_l", "hip_adduction_l", "hip_rotation_l",
    "knee_angle_l", "ankle_angle_l", "subtalar_angle_l", "mtp_angle_l",
    "lumbar_extension", "lumbar_bending", "lumbar_rotation",
]


def die(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def varint(b, p: int):
    r = 0
    s = 0
    while True:
        c = b[p]
        p += 1
        r |= (c & 0x7F) << s
        if c < 0x80:
            return r, p
        s += 7
        if s > 63:
            die("varint too long")


def walk(b, p: int, end: int):
    """Yield (field, wire_type, value) for one protobuf message b[p:end].

    value is an int for varints, (start, stop) for length-delimited fields and
    the raw bytes for fixed64/fixed32 fields."""
    while p < end:
        key, p = varint(b, p)
        f, w = key >> 3, key & 7
        if w == 0:
            v, p = varint(b, p)
        elif w == 1:
            v = bytes(b[p:p + 8])
            p += 8
        elif w == 5:
            v = bytes(b[p:p + 4])
            p += 4
        elif w == 2:
            n, p = varint(b, p)
            v = (p, p + n)
            p += n
        else:
            die(f"unsupported wire type {w}")
        if p > end:
            die("protobuf field overruns its message")
        yield f, w, v
    if p != end:
        die("protobuf message length mismatch")


def packed_varints(b, a: int, e: int) -> list[int]:
    out = []
    p = a
    while p < e:
        v, p = varint(b, p)
        out.append(v)
    if p != e:
        die("packed varint overrun")
    return out


def parse_header(b, H: int) -> dict:
    hdr = {"trials": [], "passes": [], "num_trials": None}
    for f, w, v in walk(b, 8, 8 + H):
        if f == 1 and w == 0:
            hdr["num_dofs"] = v
        elif f == 2 and w == 0:
            hdr["num_trials"] = v
        elif f == 3 and w == 0:
            hdr["raw_frame"] = v
        elif f == 4 and w == 0:
            hdr["pass_frame"] = v
        elif f == 5 and w == 2:
            ptype = 0
            for g, w2, v2 in walk(b, *v):
                if g == 1 and w2 == 0:
                    ptype = v2
            hdr["passes"].append(ptype)
        elif f == 9 and w == 2:
            t = {"name": "", "length": 0, "timestep": None, "pass_types": [], "mgr": []}
            for g, w2, v2 in walk(b, *v):
                if g == 1 and w2 == 2:
                    t["name"] = bytes(b[v2[0]:v2[1]]).decode("utf-8")
                elif g == 2:
                    t["mgr"].extend(packed_varints(b, *v2) if w2 == 2 else [v2])
                elif g == 3 and w2 == 0:
                    t["length"] = v2
                elif g == 4 and w2 == 1:
                    t["timestep"] = struct.unpack("<d", v2)[0]
                elif g == 5 and w2 == 2:
                    ptype = 0
                    for k, w3, v3 in walk(b, *v2):
                        if k == 1 and w3 == 0:
                            ptype = v3
                    t["pass_types"].append(ptype)
            hdr["trials"].append(t)
    return hdr


def trial_policy(t: dict) -> str:
    """Header-level trial decision shared by discover (b3dzip scan) and build."""
    dyn = [k for k, pt in enumerate(t["pass_types"]) if pt == DYNAMICS]
    if len(dyn) > 1:
        die(f"trial {t['name']!r}: several dynamics passes")
    if not dyn:
        return "no_dynamics_pass"
    if t["length"] == 0:
        return "empty_trial"
    if len(t["mgr"]) != t["length"]:
        die(f"trial {t['name']!r}: {len(t['mgr'])} missing_GRF_reason entries for {t['length']} frames")
    if any(r != 0 for r in t["mgr"]):
        return "missing_grf_frames"
    return "keep"


def inflate_member(path: str, name: str, crc_hex: str, cs: int, us: int, doff: int) -> bytes:
    with open(path, "rb") as fh:
        raw = fh.read()
    if len(raw) != doff + cs or raw[:4] != b"PK\x03\x04":
        die(f"{name}: local ZIP range has wrong size or signature")
    nl, el = struct.unpack_from("<HH", raw, 26)
    if raw[30:30 + nl].decode("utf-8") != name or 30 + nl + el != doff:
        die(f"{name}: local header mismatch")
    z = zlib.decompressobj(-15)
    body = z.decompress(memoryview(raw)[doff:]) + z.flush()
    if not z.eof or z.unused_data:
        die(f"{name}: DEFLATE stream does not end at member boundary")
    if len(body) != us or f"{zlib.crc32(body) & 0xFFFFFFFF:08x}" != crc_hex:
        die(f"{name}: inflated size/CRC32 mismatch")
    return body


def sanitize(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_") or "trial"


def member_parts(name: str):
    split, _, study_dir, subject, _ = name.split("/")
    study = study_dir.replace("_Formatted_No_Arm", "")
    return split, study, subject


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--members", required=True)
    ap.add_argument("--expected", required=True, help="pinned expected_trials.tsv")
    args = ap.parse_args()
    if sys.byteorder != "little":
        die("this builder copies little-endian doubles verbatim; run on a little-endian host")

    data = args.data_dir
    dl = os.path.join(data, "downloads", DATASET_ID, "members")
    samples_root = os.path.join(data, "samples", DATASET_ID)
    index_dir = os.path.join(data, "index", DATASET_ID)
    filtered_dir = os.path.join(data, "filtered", DATASET_ID)
    for d in (samples_root, index_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
    for s in FIELD_SERIES.values():
        os.makedirs(os.path.join(samples_root, s), exist_ok=True)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered_dir, exist_ok=True)

    rows = [line.rstrip("\n").split("\t") for line in open(args.members, encoding="utf-8")]
    if rows[0][0] != "member":
        die("members.tsv header missing")
    rows = sorted(rows[1:], key=lambda r: r[0])

    index_rows = []
    trial_rows = []
    stats = {"members": 0, "trials_total": 0, "trials_kept": 0, "skipped": {}, "frames_kept": 0,
             "grf_valid_frames_kept": 0, "per_study": {}}

    def skip(reason: str) -> None:
        stats["skipped"][reason] = stats["skipped"].get(reason, 0) + 1

    for name, crc_hex, cs, us, start, end, doff in rows:
        cs, us, doff = int(cs), int(us), int(doff)
        path = os.path.join(dl, name.replace("/", "__") + ".zipr")
        body = inflate_member(path, name, crc_hex, cs, us, doff)
        H = struct.unpack_from("<q", body, 0)[0]
        if not 0 < H < len(body):
            die(f"{name}: bad B3D header length {H}")
        hdr = parse_header(body, H)
        if hdr.get("num_dofs") != NUM_DOFS:
            die(f"{name}: num_dofs={hdr.get('num_dofs')} (expected 23, No_Arm only)")
        R, P = hdr["raw_frame"], hdr["pass_frame"]
        trials = hdr["trials"]
        if hdr["num_trials"] is not None and hdr["num_trials"] != len(trials):
            die(f"{name}: num_trials {hdr['num_trials']} != {len(trials)} trial headers")
        expected_body = sum(t["length"] * (R + len(t["pass_types"]) * P) for t in trials)
        if 8 + H + expected_body != len(body):
            die(f"{name}: frame body {len(body) - 8 - H} != sum(trial_length*stride) {expected_body}")
        split, study, subject = member_parts(name)
        st = stats["per_study"].setdefault(study, {"members": 0, "trials_total": 0, "trials_kept": 0,
                                                   "frames_kept": 0, "grf_valid_frames_kept": 0})
        st["members"] += 1
        stats["members"] += 1
        off = 8 + H
        for ti, t in enumerate(trials):
            T = t["length"]
            stride = R + len(t["pass_types"]) * P
            trial_off = off
            off += T * stride
            stats["trials_total"] += 1
            st["trials_total"] += 1
            decision = trial_policy(t)
            if decision != "keep":
                skip(decision)
                continue
            dyn = [k for k, pt in enumerate(t["pass_types"]) if pt == DYNAMICS]
            valid = T
            if not (t["timestep"] and t["timestep"] > 0):
                die(f"{name} trial {ti}: missing trial_timestep")
            k = dyn[0]
            bufs = {f: bytearray() for f in CHECKED_FIELDS}
            for fr in range(T):
                a = trial_off + fr * stride + R + k * P
                seen = {}
                for f, w, v in walk(body, a, a + P):
                    if f in CHECKED_FIELDS:
                        if w != 2 or v[1] - v[0] != 8 * NUM_DOFS or f in seen:
                            die(f"{name} trial {ti} frame {fr}: field {f} is not one packed run of 23 doubles")
                        seen[f] = v
                if len(seen) != len(CHECKED_FIELDS):
                    die(f"{name} trial {ti} frame {fr}: missing pos/vel/acc/tau field")
                for f, (s0, s1) in seen.items():
                    bufs[f] += body[s0:s1]
            arrays = {}
            finite = True
            for f, buf in bufs.items():
                arr = array("d")
                arr.frombytes(bytes(buf))
                if not all(map(math.isfinite, arr)):
                    finite = False
                    break
                arrays[f] = arr
            if not finite:
                skip("nonfinite_values")
                continue
            stem = f"{split}__{study}__{sanitize(subject)}__t{ti:03d}__{sanitize(t['name'])}"
            common = {
                "frames": T, "dofs": NUM_DOFS, "shape": [T, NUM_DOFS], "axes": ["frame", "dof"],
                "trial_timestep_s": t["timestep"], "source_member": name, "trial_index": ti,
                "trial_name": t["name"], "study": study, "split": split, "subject": subject,
                "dynamics_pass_position": k, "grf_valid_frames": valid,
            }
            for f, series in FIELD_SERIES.items():
                rel = os.path.join("samples", DATASET_ID, series, stem + ".f64")
                blob = bytes(bufs[f])
                with open(os.path.join(data, rel), "wb") as out:
                    out.write(blob)
                arr = arrays[f]
                index_rows.append({
                    "dataset_id": DATASET_ID, "series_id": series, "sample_path": rel,
                    "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                    "endianness": "little", "element_size_bytes": 8,
                    "sample_size_bytes": len(blob), "value_count": len(arr),
                    "role": "primary", "min": min(arr), "max": max(arr),
                    "sha256": hashlib.sha256(blob).hexdigest(), **common,
                })
            trial_rows.append((stem, name, ti, t["name"], T, t["timestep"], valid))
            stats["trials_kept"] += 1
            stats["frames_kept"] += T
            stats["grf_valid_frames_kept"] += valid
            st["trials_kept"] += 1
            st["frames_kept"] += T
            st["grf_valid_frames_kept"] += valid
        print(f"member {name}: trials={len(trials)} kept_so_far={stats['trials_kept']}", flush=True)
        del body

    expected = [line.rstrip("\n").split("\t") for line in open(args.expected, encoding="utf-8")][1:]
    want = {(m, int(ti), tn, int(T)) for m, ti, tn, T, _dt in expected}
    got = {(r[1], r[2], r[3], r[4]) for r in trial_rows}
    if want != got:
        die(f"kept trials differ from pinned expected_trials.tsv: missing={sorted(want - got)[:5]} "
            f"extra={sorted(got - want)[:5]}")
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    per_series = {}
    for r in index_rows:
        s = per_series.setdefault(r["series_id"], {"sample_count": 0, "total_size_bytes": 0, "value_count": 0})
        s["sample_count"] += 1
        s["total_size_bytes"] += r["sample_size_bytes"]
        s["value_count"] += r["value_count"]
    stats["per_series"] = per_series
    stats["dof_names"] = DOF_NAMES
    with open(os.path.join(filtered_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    with open(os.path.join(filtered_dir, "trials.tsv"), "w", encoding="utf-8") as fh:
        fh.write("sample_stem\tmember\ttrial_index\ttrial_name\tframes\ttimestep_s\tgrf_valid_frames\n")
        for row in trial_rows:
            fh.write("\t".join(str(x) for x in row) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "dof_names"}, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
