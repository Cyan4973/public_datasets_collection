#!/usr/bin/env python3
"""MALA GX450 HDR raw 32-bit GPR profiles (.rd7) from the USGS Los Planes BCS
data release (doi:10.5066/P15NWH3K) -> one little-endian int32 sample per
profile.

Subcommands:
  check-zip  validate the downloaded zip inventory and every RAD/RD7 pair
  build      emit samples + samples.jsonl + ingest stats
  verify     independently re-derive every sample from the zip and check
             index, stats, manifest totals and non-degeneracy

Pure standard library. The zip is read through its central directory with
zipfile (CRC-checked by zipfile on read).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tomllib
import zipfile
from array import array

DATASET_ID = "usgs_sciencebase_mala_gx_hdr_gpr_rd7_trace_i32"
SERIES_ID = "gx450_hdr_gpr_raw_trace_i32"
ZIP_NAME = "raw_450-MHz_GPR_near_LosPlanes_BCS_MX.zip"
ROOT_PREFIX = "raw_450-MHz_GPR_near_LosPlanes_BCS_MX/"
EXPECTED_PROFILES = 32
EXPECTED_ANTENNA_PREFIX = "GX450 HDR"
MEMBER_RE = re.compile(r"^raw_450-MHz_GPR_near_LosPlanes_BCS_MX/(?:([A-Za-z0-9_\-]+)/)?(DAT_\d{4})\.rd7$")
INT32_MIN = -(2**31)


def log(msg: str) -> None:
    print(msg, flush=True)


def fail(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


def parse_rad(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        out[key.strip().upper()] = value.strip()
    return out


def profile_inventory(zf: zipfile.ZipFile) -> list[dict]:
    """Return the sorted list of RD7 profiles with their parsed RAD geometry.

    Fails on any RD7 without a RAD sibling, a non-GX450-HDR antenna, a size
    mismatch against 4*SAMPLES*LAST TRACE, or an unexpected profile count.
    """
    names = {info.filename: info for info in zf.infolist()}
    profiles = []
    for name, info in names.items():
        if not name.lower().endswith(".rd7"):
            continue
        m = MEMBER_RE.match(name)
        if not m:
            fail(f"unexpected rd7 member path {name!r}")
        folder = m.group(1) or "root"
        stem = name[: -len(".rd7")]
        rad_name = stem + ".rad"
        if rad_name not in names:
            fail(f"missing RAD header for {name}")
        rad = parse_rad(zf.read(rad_name).decode("latin-1"))
        antenna = rad.get("ANTENNAS", "")
        if not antenna.startswith(EXPECTED_ANTENNA_PREFIX):
            fail(f"{rad_name}: ANTENNAS={antenna!r} is not {EXPECTED_ANTENNA_PREFIX}")
        try:
            samples = int(rad["SAMPLES"])
            traces = int(rad["LAST TRACE"])
            timewindow = float(rad["TIMEWINDOW"])
            frequency = float(rad["FREQUENCY"])
        except (KeyError, ValueError) as exc:
            fail(f"{rad_name}: malformed geometry ({exc})")
        if samples <= 0 or traces <= 0:
            fail(f"{rad_name}: non-positive geometry SAMPLES={samples} LAST TRACE={traces}")
        expected = 4 * samples * traces
        if info.file_size != expected:
            fail(
                f"{name}: size {info.file_size} != 4*SAMPLES*LAST_TRACE "
                f"= 4*{samples}*{traces} = {expected}"
            )
        profiles.append(
            {
                "member": name,
                "rad_member": rad_name,
                "folder": folder,
                "profile": m.group(2),
                "samples_per_trace": samples,
                "traces": traces,
                "timewindow_ns": timewindow,
                "frequency_mhz": frequency,
                "antenna": antenna,
                "member_size": info.file_size,
                "member_crc32": info.CRC,
            }
        )
    profiles.sort(key=lambda p: p["member"])
    if len(profiles) != EXPECTED_PROFILES:
        fail(f"expected {EXPECTED_PROFILES} rd7 profiles, found {len(profiles)}")
    keys = [(p["folder"], p["profile"]) for p in profiles]
    if len(set(keys)) != len(keys):
        fail("duplicate folder/profile keys")
    # One acquisition regime: identical samples per trace, time window, and
    # sampling frequency for every profile.
    for field in ("samples_per_trace", "timewindow_ns", "frequency_mhz"):
        values = sorted({p[field] for p in profiles})
        if len(values) != 1:
            fail(f"mixed acquisition regime: {field} takes values {values}")
    return profiles


def sample_relpath(p: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{p['folder']}_{p['profile']}.i32"


def decode_le_int32(raw: bytes) -> array:
    a = array("i")
    if a.itemsize != 4:
        fail("platform array('i') is not 4 bytes")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def to_le_bytes(a: array) -> bytes:
    if sys.byteorder != "little":
        b = array("i", a)
        b.byteswap()
        return b.tobytes()
    return a.tobytes()


def profile_stats(a: array, samples: int, traces: int) -> dict:
    lo = min(a)
    hi = max(a)
    trace_hashes = set()
    constant_traces = 0
    nbytes = samples * 4
    raw = a.tobytes()
    for t in range(traces):
        chunk = raw[t * nbytes : (t + 1) * nbytes]
        trace_hashes.add(hashlib.blake2b(chunk, digest_size=16).digest())
        tr = a[t * samples : (t + 1) * samples]
        if min(tr) == max(tr):
            constant_traces += 1
    int32_min_count = a.count(INT32_MIN)
    return {
        "min": lo,
        "max": hi,
        "distinct_traces": len(trace_hashes),
        "constant_traces": constant_traces,
        "int32_min_count": int32_min_count,
    }


def check_profile_values(p: dict, st: dict) -> None:
    if st["min"] == st["max"]:
        fail(f"{p['member']}: constant profile")
    if st["constant_traces"]:
        fail(f"{p['member']}: {st['constant_traces']} constant traces")
    if st["distinct_traces"] < 0.9 * p["traces"]:
        fail(f"{p['member']}: only {st['distinct_traces']} distinct traces of {p['traces']}")
    # A genuine HDR record uses the upper bytes: the direct wave must exceed
    # the 16-bit range by orders of magnitude.
    if max(abs(st["min"]), abs(st["max"])) < 2**24:
        fail(f"{p['member']}: peak |value| below 2^24, not a full-range HDR record")


def cmd_check_zip(args: argparse.Namespace) -> None:
    with zipfile.ZipFile(args.zip) as zf:
        bad = zf.testzip()
        if bad is not None:
            fail(f"zip CRC failure in member {bad}")
        profiles = profile_inventory(zf)
    total = sum(p["member_size"] for p in profiles)
    log(
        f"zip ok: {len(profiles)} GX450 HDR rd7 profiles, "
        f"{total} rd7 bytes, samples/trace={profiles[0]['samples_per_trace']}, "
        f"timewindow={profiles[0]['timewindow_ns']} ns"
    )


def cmd_build(args: argparse.Namespace) -> None:
    data_root = args.data_root
    series_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    stats_path = os.path.join(data_root, "filtered", DATASET_ID, "ingest_stats.json")
    zip_path = os.path.join(data_root, "downloads", DATASET_ID, ZIP_NAME)
    if not os.path.isfile(zip_path):
        fail(f"missing {zip_path}; run download.sh first")
    os.makedirs(series_dir, exist_ok=True)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    os.makedirs(os.path.dirname(stats_path), exist_ok=True)
    for old in os.listdir(series_dir):
        if old.endswith(".i32"):
            os.remove(os.path.join(series_dir, old))

    rows = []
    with zipfile.ZipFile(zip_path) as zf:
        profiles = profile_inventory(zf)
        for p in profiles:
            raw = zf.read(p["member"])  # zipfile verifies CRC-32
            if len(raw) != p["member_size"]:
                fail(f"{p['member']}: short read")
            a = decode_le_int32(raw)
            if len(a) != p["samples_per_trace"] * p["traces"]:
                fail(f"{p['member']}: value count mismatch")
            st = profile_stats(a, p["samples_per_trace"], p["traces"])
            check_profile_values(p, st)
            out = to_le_bytes(a)
            rel = sample_relpath(p)
            dst = os.path.join(data_root, rel)
            tmp = dst + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(out)
            os.replace(tmp, dst)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(out),
                "value_count": len(a),
                "source_member": p["member"],
                "rad_member": p["rad_member"],
                "antenna": p["antenna"],
                "traces": p["traces"],
                "samples_per_trace": p["samples_per_trace"],
                "timewindow_ns": p["timewindow_ns"],
                "min": st["min"],
                "max": st["max"],
                "int32_min_count": st["int32_min_count"],
                "distinct_traces": st["distinct_traces"],
                "sha256": hashlib.sha256(out).hexdigest(),
            }
            rows.append(row)
            log(
                f"emit {rel} traces={p['traces']} samples={p['samples_per_trace']} "
                f"values={len(a)} min={st['min']} max={st['max']}"
            )

    tmp_index = index_path + ".tmp"
    with open(tmp_index, "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp_index, index_path)

    agg = hashlib.sha256()
    for row in rows:
        agg.update(row["sha256"].encode() + b"\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": sum(r["value_count"] for r in rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_traces": sum(r["traces"] for r in rows),
        "samples_per_trace": rows[0]["samples_per_trace"],
        "timewindow_ns": rows[0]["timewindow_ns"],
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "int32_min_count": sum(r["int32_min_count"] for r in rows),
        "aggregate_sha256": agg.hexdigest(),
    }
    with open(stats_path, "w") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
        fh.write("\n")
    log("stats " + json.dumps(stats, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    data_root = args.data_root
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    stats_path = os.path.join(data_root, "filtered", DATASET_ID, "ingest_stats.json")
    zip_path = os.path.join(data_root, "downloads", DATASET_ID, ZIP_NAME)
    series_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)

    with open(args.manifest, "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ms = series[0]

    with open(index_path) as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")

    on_disk = sorted(f for f in os.listdir(series_dir) if not f.startswith("."))
    expected_files = sorted(os.path.basename(r["sample_path"]) for r in rows)
    if on_disk != expected_files:
        fail("sample directory does not match the index")

    seen_hashes = set()
    total_values = 0
    total_bytes = 0
    gmin = None
    gmax = None
    with zipfile.ZipFile(zip_path) as zf:
        profiles = profile_inventory(zf)
        if len(profiles) != len(rows):
            fail(f"index has {len(rows)} rows, zip has {len(profiles)} profiles")
        for p in profiles:
            rel = sample_relpath(p)
            row = by_path.get(rel)
            if row is None:
                fail(f"index missing {rel}")
            for key, val in (
                ("dataset_id", DATASET_ID),
                ("series_id", SERIES_ID),
                ("numeric_kind", "int"),
                ("bit_width", 32),
                ("endianness", "little"),
                ("element_size_bytes", 4),
            ):
                if row.get(key) != val:
                    fail(f"{rel}: index {key}={row.get(key)!r} != {val!r}")
            with open(os.path.join(data_root, rel), "rb") as fh:
                out = fh.read()
            src = zf.read(p["member"])
            if out != src:
                fail(f"{rel}: bytes differ from source member {p['member']}")
            n = p["samples_per_trace"] * p["traces"]
            if len(out) != 4 * n or row["value_count"] != n or row["sample_size_bytes"] != len(out):
                fail(f"{rel}: size/value_count mismatch")
            a = decode_le_int32(out)
            st = profile_stats(a, p["samples_per_trace"], p["traces"])
            check_profile_values(p, st)
            if row["min"] != st["min"] or row["max"] != st["max"]:
                fail(f"{rel}: index min/max differ from stored int32 values")
            digest = hashlib.sha256(out).hexdigest()
            if row["sha256"] != digest:
                fail(f"{rel}: sha256 mismatch")
            if digest in seen_hashes:
                fail(f"{rel}: duplicate sample content")
            seen_hashes.add(digest)
            total_values += n
            total_bytes += len(out)
            gmin = st["min"] if gmin is None else min(gmin, st["min"])
            gmax = st["max"] if gmax is None else max(gmax, st["max"])

    with open(stats_path) as fh:
        stats = json.load(fh)
    for key, val in (
        ("sample_count", len(rows)),
        ("total_values", total_values),
        ("total_size_bytes", total_bytes),
        ("min", gmin),
        ("max", gmax),
    ):
        if stats.get(key) != val:
            fail(f"ingest stats {key}={stats.get(key)!r} != recomputed {val!r}")
    if ms["sample_count"] != len(rows):
        fail(f"manifest sample_count {ms['sample_count']} != realized {len(rows)}")
    if ms["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {ms['total_size_bytes']} != realized {total_bytes}")
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2]
    if total_values < 10000 or median < 1000:
        fail("below acceptance floor")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    log(
        f"verify ok: {len(rows)} samples, {total_values} values, {total_bytes} bytes, "
        f"median {median} values, min {gmin}, max {gmax}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-zip")
    c.add_argument("--zip", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--data-root", required=True)
    v.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"check-zip": cmd_check_zip, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
