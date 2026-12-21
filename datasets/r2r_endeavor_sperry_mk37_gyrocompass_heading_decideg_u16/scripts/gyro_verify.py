#!/usr/bin/env python3
"""Independent verification of the Endeavor Gyro1 heading samples.

Re-reads every pinned bag and re-parses each Gyro1-HDT log with a separate
parser that splits bytes and uses no regex. It re-applies the same acceptance
rules: valid line shape, NMEA XOR checksum, exactly one decimal, 360.0
stored as 0, codes above 3600 rejected, and whole files dropped for fewer
than 1,000 values, more than 1% rejected lines, or a constant heading.
It then requires that:
- the sample files are byte-identical to the re-derived arrays;
- the index rows are complete and consistent (sizes, counts, sha256, and
  min/max from the stored dtype);
- the manifest's sample_count and total_size_bytes equal the realized output;
- the protocol floors hold, and there is no constant, near-constant or
  duplicate primary sample.
"""
from __future__ import annotations

import argparse
import csv
import functools
import hashlib
import json
import operator
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "r2r_endeavor_sperry_mk37_gyrocompass_heading_decideg_u16"
PRIMARY = "gyro1_true_heading_decideg_u16"
LICENSES = {
    "Creative Commons - Public Domain Mark 1.0",
    "Creative Commons - Public Domain Dedication CC0 1.0 Universal. "
    "https://creativecommons.org/publicdomain/zero/1.0/",
}
HEX = b"0123456789ABCDEFabcdef"


def die(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def digits(b: bytes) -> bool:
    return len(b) > 0 and all(48 <= c <= 57 for c in b)


def good_date(d: bytes) -> bool:
    return len(d) == 10 and d[2:3] == b"/" and d[5:6] == b"/" and digits(d[0:2]) and \
        digits(d[3:5]) and digits(d[6:10])


def good_clock(t: bytes) -> bool:
    hms, dot, frac = t.partition(b".")
    return bool(dot) and digits(frac) and len(hms) == 8 and hms[2:3] == b":" and \
        hms[5:6] == b":" and digits(hms[0:2]) and digits(hms[3:5]) and digits(hms[6:8])


def reparse(raw: bytes):
    """Return (keep, codes)."""
    codes: list[int] = []
    lines = rejected = 0
    xor_cache: dict[bytes, int] = {}
    for line in raw.split(b"\n"):
        line = line.rstrip(b"\r")
        if not line:
            continue
        lines += 1
        # date, clock, '$'+payload*CS ; payload itself contains commas
        first = line.find(b",")
        second = line.find(b",", first + 1)
        if first != 10 or second < 0:
            rejected += 1
            continue
        date, clock, rest = line[:first], line[first + 1:second], line[second + 1:]
        if not (good_date(date) and good_clock(clock)) or rest[:1] != b"$" or \
                rest.count(b"*") != 1:
            rejected += 1
            continue
        payload, ck = rest[1:].split(b"*")
        if len(ck) != 2 or any(c not in HEX for c in ck):
            rejected += 1
            continue
        x = xor_cache.get(payload)
        if x is None:
            x = xor_cache[payload] = functools.reduce(operator.xor, payload, 0)
        fields = payload.split(b",")
        if fields[0] != b"HEHDT" or x != int(ck, 16):
            rejected += 1
            continue
        if len(fields) != 3 or fields[2] != b"T":
            rejected += 1
            continue
        whole, dot, dec = fields[1].partition(b".")
        if not dot or len(dec) != 1 or not digits(dec) or not digits(whole) or len(whole) > 3:
            rejected += 1
            continue
        code = int(whole) * 10 + int(dec)
        if code > 3600:
            rejected += 1
            continue
        codes.append(0 if code == 3600 else code)
    keep = not (lines and rejected * 100 > lines) and len(codes) >= 1000 and \
        min(codes) != max(codes)
    return keep, codes


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_root
    manifest = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {PRIMARY}:
        die(f"manifest series {sorted(series)}")
    s = series[PRIMARY]
    for k, v in (("role", "primary"), ("numeric_kind", "uint"), ("bit_width", 16),
                 ("endianness", "little")):
        if s.get(k) != v:
            die(f"manifest series {k}={s.get(k)!r}")
    with (a.recipe_dir / "sources.tsv").open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    pinned = {}
    with (a.recipe_dir / "files.tsv").open(newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            pinned[(r["cruise_id"], r["fileset_id"], r["member"])] = (int(r["size_bytes"]), r["md5"])
    if any(src["license"] not in LICENSES for src in sources):
        die("non-permissive license pinned")
    if len({src["cruise_id"] for src in sources}) != len(sources):
        die("more than one bag per cruise pinned")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count", "sha256", "min", "max"):
            if k not in r:
                die(f"index row lacks {k}: {r.get('sample_path')}")
        if r["dataset_id"] != DATASET_ID or r["series_id"] != PRIMARY or \
                r["endianness"] != "little" or r["numeric_kind"] != "uint":
            die(f"bad index row {r['sample_path']}")
        if r["sample_path"] in by_path:
            die(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected = {}
    n_members = 0
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        bag = root / "downloads" / DATASET_ID / "bags" / f"{cruise}_{fileset}_gyrocompass.tar.gz"
        root_prefix = f"{cruise}/{fileset}/"
        saw_info = False
        with tarfile.open(bag, mode="r|gz") as tf:
            for m in tf:
                if not m.isfile():
                    continue
                if not m.name.startswith(root_prefix):
                    die(f"{bag.name}: member outside bag root {m.name}")
                rel = m.name[len(root_prefix):]
                if rel == "bag-info.txt":
                    text = tf.extractfile(m).read().decode("utf-8")
                    fields = {}
                    for l in text.splitlines():
                        if l.startswith("R2R-"):
                            k, _, v = l.partition(":")
                            fields.setdefault(k, []).append(v.strip())
                    if fields.get("R2R-License") != [src["license"]] or \
                            fields.get("R2R-DeviceModel") != ["Sperry MK-37"] or \
                            fields.get("R2R-FormatID") != ["100167"] or \
                            fields.get("R2R-DeviceType") != ["gyrocompass"]:
                        die(f"{bag.name}: bag-info identity/license {fields}")
                    saw_info = True
                    continue
                if not rel.startswith("data/"):
                    continue
                key = (cruise, fileset, rel)
                if key not in pinned or not rel.startswith("data/Gyro1-HDT_"):
                    die(f"unpinned member {key}")
                raw = tf.extractfile(m).read()
                if (len(raw), hashlib.md5(raw).hexdigest()) != pinned[key]:
                    die(f"md5/size mismatch {key}")
                n_members += 1
                keep, codes = reparse(raw)
                if keep:
                    stamp = rel.split("_", 1)[1].rsplit(".", 1)[0]
                    path = f"samples/{DATASET_ID}/{PRIMARY}/{cruise}_{stamp}.u16"
                    expected[path] = (struct.pack(f"<{len(codes)}H", *codes), codes)
        if not saw_info:
            die(f"{bag.name}: no bag-info.txt")
    if n_members != len(pinned):
        die(f"read {n_members} members, pinned {len(pinned)}")
    if set(expected) != set(by_path):
        die(f"sample set differs: missing={sorted(set(expected) - set(by_path))[:3]} "
            f"extra={sorted(set(by_path) - set(expected))[:3]}")
    on_disk = {str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID / PRIMARY).iterdir()}
    if on_disk != set(expected) or \
            {p.name for p in (root / "samples" / DATASET_ID).iterdir()} != {PRIMARY}:
        die("stray or missing files under samples/")

    hashes = set()
    n_samples = n_bytes = 0
    counts = []
    for path, (blob, vals) in sorted(expected.items()):
        r = by_path[path]
        data = (root / path).read_bytes()
        if data != blob:
            die(f"byte mismatch {path}")
        if (r["bit_width"], r["element_size_bytes"], r["sample_size_bytes"], r["value_count"]) != (
                16, 2, len(data), len(vals)):
            die(f"index geometry mismatch {path}")
        if r["sha256"] != hashlib.sha256(data).hexdigest() or r["min"] != min(vals) or \
                r["max"] != max(vals):
            die(f"index hash/min/max mismatch {path}")
        if min(vals) == max(vals) or len(set(vals)) < 3 or max(vals) > 3599:
            die(f"degenerate or out-of-lattice sample {path}")
        if r["sha256"] in hashes:
            die(f"duplicate primary sample {path}")
        hashes.add(r["sha256"])
        counts.append(len(vals))
        n_samples += 1
        n_bytes += len(data)
    if (s["sample_count"], s["total_size_bytes"]) != (n_samples, n_bytes):
        die(f"manifest declares {s['sample_count']}/{s['total_size_bytes']} "
            f"but realized {n_samples}/{n_bytes}")
    counts.sort()
    median = counts[len(counts) // 2]
    if sum(counts) < 10000 or median < 1000 or n_samples < 5:
        die(f"below floor values={sum(counts)} median={median} samples={n_samples}")
    if n_bytes > 1_000_000_000:
        die("primary output above 1 GB")
    print(json.dumps(dict(primary_samples=n_samples, primary_bytes=n_bytes,
                          primary_values=sum(counts), median_values=median,
                          members_checked=n_members), sort_keys=True))


if __name__ == "__main__":
    main()
