#!/usr/bin/env python3
"""Independent verifier for dataverse_vsb_covered_conductor_pd_signals_i8.

Re-decodes every downloaded prefix with the standard-library tarfile stream
reader (not the build's hand-written walker), and checks that:
  - the set of samples equals the set of complete <measID>_<phase>.bin.gz
    members across the 16 prefixes, and each sample is byte-identical to the
    gunzipped member (exactly 800,000 int8 values, no rescaling);
  - the index rows are complete and consistent (paths, sizes, min/max, sha256);
  - the manifest sample_count / total_size_bytes match the realized output;
  - no (measID, phase) repeats, no two samples are byte-identical;
  - no sample is constant or degenerate (>= 16 distinct codes, no code holds
    more than half the record, a 50 Hz fundamental of at least 2 codes);
  - optional pinned member list (members.sha256.tsv) matches exactly.
Clipped/rail values are kept (same policy as build) and reported.
"""
from __future__ import annotations

import collections
import csv
import gzip
import hashlib
import json
import math
import os
import re
import sys
import tarfile
import tomllib

SIGNAL_BYTES = 800_000
MEMBER_RE = re.compile(r"^(part[1-4]_[12]_[AB])/([0-9]+)_([123])\.bin\.gz$")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def read_prefix_members(path: str, stem: str) -> dict:
    out = {}
    tf = tarfile.open(path, "r|gz")
    try:
        for m in tf:
            if not m.isfile():
                continue
            mm = MEMBER_RE.match(m.name)
            if not mm:
                continue
            try:
                data = tf.extractfile(m).read()
            except (tarfile.ReadError, EOFError, OSError):
                break  # trailing partial member
            if len(data) != m.size:
                break
            if mm.group(1) != stem:
                fail(f"{m.name} not under {stem}/")
            out[m.name] = gzip.decompress(data)
    except (tarfile.ReadError, EOFError):
        pass  # truncated header at the end of the prefix
    return out


def fundamental(signal: bytes) -> float:
    step = 32
    n = len(signal) // step
    re_acc = im_acc = 0.0
    for i in range(n):
        b = signal[i * step]
        v = b - 256 if b > 127 else b
        a = 2.0 * math.pi * i / n
        re_acc += v * math.cos(a)
        im_acc -= v * math.sin(a)
    return 2.0 * math.hypot(re_acc, im_acc) / n


def main() -> None:
    recipe_dir, data_root, prefix_bytes = sys.argv[1], sys.argv[2], int(sys.argv[3])
    manifest = tomllib.loads(open(os.path.join(recipe_dir, "manifest.toml"), encoding="utf-8").read())
    dataset_id = manifest["dataset_id"]
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1:
        fail("expected exactly one primary series")
    series = series[0]
    sid = series["id"]
    if (series["numeric_kind"], series["bit_width"]) != ("int", 8):
        fail("manifest series must be int8")

    with open(os.path.join(recipe_dir, "sources.tsv"), newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    prefix_dir = os.path.join(data_root, "downloads", dataset_id, "prefixes")
    expected = {}
    for src in sources:
        stem = src["part_file"][:-len(".tar.gz")]
        path = os.path.join(prefix_dir, f"{stem}.prefix{prefix_bytes}.tar.gz")
        if os.path.getsize(path) != prefix_bytes:
            fail(f"{path} size != {prefix_bytes}")
        members = read_prefix_members(path, stem)
        if not members:
            fail(f"{path} decodes to no complete members")
        for name, sig in members.items():
            if len(sig) != SIGNAL_BYTES:
                fail(f"{name} gunzips to {len(sig)} bytes")
            expected[(src["part_file"], name)] = hashlib.sha256(sig).hexdigest()
        print(f"verify part {src['part_file']}: complete_members={len(members)}")

    index_path = os.path.join(data_root, "index", dataset_id, "samples.jsonl")
    rows = [json.loads(line) for line in open(index_path, encoding="utf-8") if line.strip()]
    seen_keys, seen_hash, got = set(), set(), {}
    rail_samples = rail_values = 0
    amps = []
    for i, row in enumerate(rows, 1):
        for k in INDEX_KEYS:
            if k not in row:
                fail(f"index row {i} missing {k}")
        if row["dataset_id"] != dataset_id or row["series_id"] != sid:
            fail(f"index row {i} dataset/series mismatch")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("int", 8, "little", 1):
            fail(f"index row {i} type fields wrong")
        if row["value_count"] != SIGNAL_BYTES or row["sample_size_bytes"] != SIGNAL_BYTES:
            fail(f"index row {i} size fields wrong")
        path = os.path.join(data_root, row["sample_path"])
        with open(path, "rb") as fh:
            raw = fh.read()
        if len(raw) != SIGNAL_BYTES:
            fail(f"{path} has {len(raw)} bytes")
        digest = hashlib.sha256(raw).hexdigest()
        if digest != row["sha256"]:
            fail(f"{path} sha256 differs from index")
        if digest in seen_hash:
            fail(f"{path} duplicates another sample")
        seen_hash.add(digest)
        mm = MEMBER_RE.match(row["source_member"])
        if not mm or (int(mm.group(2)), int(mm.group(3))) != (row["meas_id"], row["phase"]):
            fail(f"index row {i} member/meas/phase inconsistent")
        key = (row["meas_id"], row["phase"])
        if key in seen_keys:
            fail(f"signal {key} appears twice")
        seen_keys.add(key)
        got[(row["part_file"], row["source_member"])] = digest

        counts = collections.Counter(raw)
        vals = [(b - 256 if b > 127 else b) for b in counts]
        if min(vals) != row["min"] or max(vals) != row["max"]:
            fail(f"{path} min/max differ from index")
        if len(counts) < 16:
            fail(f"{path} degenerate: only {len(counts)} distinct codes")
        if max(counts.values()) > SIGNAL_BYTES // 2:
            fail(f"{path} degenerate: one code holds over half the record")
        amp = fundamental(raw)
        if amp < 2.0:
            fail(f"{path} has no 50 Hz fundamental (amp {amp:.2f})")
        amps.append(amp)
        rv = counts.get(0x80, 0) + sum(c for b, c in counts.items() if 122 <= b <= 127)
        rail_values += rv
        rail_samples += 1 if rv else 0

    if got != expected:
        missing = sorted(set(expected) - set(got))[:5]
        extra = sorted(set(got) - set(expected))[:5]
        diff = sorted(k for k in set(got) & set(expected) if got[k] != expected[k])[:5]
        fail(f"samples differ from independently decoded members: missing={missing} extra={extra} sha_diff={diff}")

    pins = os.path.join(recipe_dir, "members.sha256.tsv")
    if os.path.exists(pins):
        with open(pins, newline="") as fh:
            pinned = {(r["part_file"], r["member"]): r["sha256"] for r in csv.DictReader(fh, delimiter="\t")}
        if pinned != got:
            fail("realized members differ from members.sha256.tsv")
        print(f"pinned member list matched ({len(pinned)})")

    n = len(rows)
    if n != series["sample_count"]:
        fail(f"manifest sample_count {series['sample_count']} != {n}")
    if n * SIGNAL_BYTES != series["total_size_bytes"]:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != {n * SIGNAL_BYTES}")
    sample_dir = os.path.join(data_root, "samples", dataset_id, sid)
    on_disk = [f for f in os.listdir(sample_dir) if f.endswith(".bin")]
    if len(on_disk) != n:
        fail(f"{len(on_disk)} sample files on disk but {n} index rows")
    amps.sort()
    print(f"verify ok: samples={n} bytes={n * SIGNAL_BYTES} parts={len({k[0] for k in got})} "
          f"rail_samples={rail_samples} rail_value_share={rail_values / (n * SIGNAL_BYTES):.2e} "
          f"fundamental_amp min/median/max={amps[0]:.1f}/{amps[n // 2]:.1f}/{amps[-1]:.1f}")


if __name__ == "__main__":
    main()
