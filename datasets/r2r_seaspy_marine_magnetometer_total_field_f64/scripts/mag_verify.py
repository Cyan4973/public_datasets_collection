#!/usr/bin/env python3
"""Independent verification of the SeaSPY total-field samples.

Re-reads every pinned bag, re-parses each daily log with a separate,
regex-free fixed-template scanner (every ' F:' occurrence is checked against
the 64-byte transceiver template, with integer milli-nT arithmetic), re-applies
the same keep policy (Q:99 and 15,000,000 <= F_mnT <= 75,000,000; whole files
with < 1,000 kept readings or a constant field dropped), and requires: sample
files byte-identical to the re-derived arrays; index rows complete and
consistent (sizes, counts, min/max from the stored float64, sha256); every
stored value on the 0.001 nT lattice; the manifest's sample_count and
total_size_bytes equal to the realized output; the protocol floors; no
constant, near-constant or duplicate sample.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "r2r_seaspy_marine_magnetometer_total_field_f64"
PRIMARY = "seaspy_total_field_nt_f64"
LICENSES = {
    "Creative Commons - Public Domain Mark 1.0",
    "Creative Commons - Public Domain Dedication CC0 1.0 Universal. "
    "https://creativecommons.org/publicdomain/zero/1.0/",
}
# '9' = ASCII digit, '#' = '+' or '-', everything else literal.
TEMPLATE = b"*99.999/99:99:99.9 F:999999.999 S:999 D:#999.9m  L9 9999ms Q:99"
F_OFFSET = TEMPLATE.index(b" F:")        # position of ' F:' inside the template
VAL_OFFSET = TEMPLATE.index(b"F:") + 2   # first digit of the field value
Q_OFFSET = TEMPLATE.index(b"Q:") + 2
MIN_MNT, MAX_MNT = 15_000_000, 75_000_000


def die(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def matches_template(chunk: bytes) -> bool:
    if len(chunk) != len(TEMPLATE):
        return False
    for t, c in zip(TEMPLATE, chunk):
        if t == 57:  # '9'
            if not 48 <= c <= 57:
                return False
        elif t == 35:  # '#'
            if c not in (43, 45):
                return False
        elif t != c:
            return False
    return True


def reparse(raw: bytes) -> list[int]:
    """Kept readings of one log as integer milli-nT, in file order."""
    kept: list[int] = []
    pos = raw.find(b" F:")
    while pos != -1:
        start = pos - F_OFFSET
        if start >= 0:
            chunk = raw[start:start + len(TEMPLATE)]
            if matches_template(chunk):
                digits = chunk[VAL_OFFSET:VAL_OFFSET + 6] + chunk[VAL_OFFSET + 7:VAL_OFFSET + 10]
                mnt = int(digits)
                if chunk[Q_OFFSET:Q_OFFSET + 2] == b"99" and MIN_MNT <= mnt <= MAX_MNT:
                    kept.append(mnt)
        pos = raw.find(b" F:", pos + 3)
    return kept


def sample_name(cruise: str, rel: str) -> str:
    base = rel[len("data/"):]
    if base.lower().endswith(".raw"):
        base = base[:-4]
    return f"{cruise}_{base}"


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
    with (a.recipe_dir / "sources.tsv").open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    pinned = {}
    with (a.recipe_dir / "files.tsv").open(newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            pinned[(r["cruise_id"], r["fileset_id"], r["member"])] = (int(r["size_bytes"]), r["md5"])
    if any(s["license"] not in LICENSES for s in sources):
        die("non-permissive license pinned")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count", "float_format"):
            if k not in r:
                die(f"index row lacks {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["float_format"]) != (
                DATASET_ID, PRIMARY, "float", 64, "little", 8, "ieee754"):
            die(f"bad index row {r['sample_path']}")
        if r["sample_path"] in by_path:
            die(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected: dict[str, list[int]] = {}
    n_members = 0
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        bag = root / "downloads" / DATASET_ID / "bags" / f"{cruise}_{fileset}_magnetometer.tar.gz"
        root_prefix = f"{cruise}/{fileset}/"
        with tarfile.open(bag, mode="r|gz") as tf:
            for m in tf:
                if not m.isfile():
                    continue
                rel = m.name[len(root_prefix):]
                if rel == "bag-info.txt":
                    text = tf.extractfile(m).read().decode("utf-8")
                    lic = [l.split(":", 1)[1].strip() for l in text.splitlines()
                           if l.startswith("R2R-License:")]
                    fmt = [l.split(":", 1)[1].strip() for l in text.splitlines()
                           if l.startswith("R2R-FormatID:")]
                    if lic != [src["license"]] or fmt != [src["format_id"]]:
                        die(f"{bag.name}: license/format lines {lic} {fmt}")
                    continue
                if not rel.startswith("data/"):
                    continue
                key = (cruise, fileset, rel)
                if key not in pinned:
                    die(f"unpinned member {key}")
                raw = tf.extractfile(m).read()
                if (len(raw), hashlib.md5(raw).hexdigest()) != pinned[key]:
                    die(f"md5/size mismatch {key}")
                n_members += 1
                kept = reparse(raw)
                if len(kept) >= 1000 and min(kept) != max(kept):
                    path = f"samples/{DATASET_ID}/{PRIMARY}/{sample_name(cruise, rel)}.f64"
                    if path in expected:
                        die(f"sample name collision {path}")
                    expected[path] = kept
    if n_members != len(pinned):
        die(f"read {n_members} members, pinned {len(pinned)}")
    if set(expected) != set(by_path):
        die(f"sample set differs: missing={sorted(set(expected) - set(by_path))[:3]} "
            f"extra={sorted(set(by_path) - set(expected))[:3]}")
    on_disk = {str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID / PRIMARY).iterdir()}
    series_dirs = {p.name for p in (root / "samples" / DATASET_ID).iterdir()}
    if on_disk != set(expected) or series_dirs != {PRIMARY}:
        die("stray or missing files under samples/")

    hashes = set()
    n_samples = n_bytes = n_values = 0
    counts = []
    for path, kept in sorted(expected.items()):
        r = by_path[path]
        data = (root / path).read_bytes()
        if len(data) != 8 * len(kept):
            die(f"size mismatch {path}")
        stored = struct.unpack(f"<{len(kept)}d", data)
        for v, mnt in zip(stored, kept):
            # Correctly rounded decimal -> double: mnt/1000 (true division is
            # correctly rounded) must equal the stored double bit for bit.
            if v != mnt / 1000 or not math.isfinite(v):
                die(f"value mismatch in {path}: {v!r} vs {mnt}")
            if round(v * 1000) != mnt:
                die(f"value off 0.001 nT lattice in {path}: {v!r}")
        if (r["sample_size_bytes"], r["value_count"]) != (len(data), len(kept)):
            die(f"index geometry mismatch {path}")
        if r["sha256"] != hashlib.sha256(data).hexdigest() or r["min"] != min(stored) or r["max"] != max(stored):
            die(f"index hash/min/max mismatch {path}")
        if not (15000.0 <= min(stored) and max(stored) <= 75000.0):
            die(f"value out of range {path}")
        if len(set(kept)) < 50 or max(kept) - min(kept) < 100:  # < 50 distinct or < 0.1 nT span
            die(f"degenerate sample {path}")
        if r["sha256"] in hashes:
            die(f"duplicate sample {path}")
        hashes.add(r["sha256"])
        n_samples += 1
        n_bytes += len(data)
        n_values += len(kept)
        counts.append(len(kept))
    s = series[PRIMARY]
    if (s["sample_count"], s["total_size_bytes"]) != (n_samples, n_bytes):
        die(f"manifest declares {s['sample_count']}/{s['total_size_bytes']} but realized {n_samples}/{n_bytes}")
    counts.sort()
    median = counts[len(counts) // 2]
    if (n_values < 10000 and n_bytes < 100_000) or median < 1000:
        die(f"below floor values={n_values} median={median}")
    if n_bytes > 1_000_000_000:
        die("primary output above 1 GB")
    print(json.dumps(dict(primary_samples=n_samples, primary_bytes=n_bytes, primary_values=n_values,
                          median_values=median, members_checked=n_members), sort_keys=True))


if __name__ == "__main__":
    main()
