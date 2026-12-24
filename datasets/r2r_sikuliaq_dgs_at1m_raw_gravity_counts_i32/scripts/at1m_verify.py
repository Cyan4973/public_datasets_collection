#!/usr/bin/env python3
"""Independent verification of the DgS AT1M raw dgravity samples.

Re-reads every pinned bag, re-parses each daily log with a separate,
regex-free byte-level parser, re-applies the same line and file policy
(19 tokens, integer/decimal token shapes, checksum == sum of tokens 1-11,
fatal unknown firmware, status-word rule: a record is operating only when
(status & 10) == 10, non-operating records are never emitted and a file with
more than 1% non-operating checksum-valid records is dropped, <1,000 records /
>1% malformed / constant / duplicate drops), and requires: sample files byte-identical to the re-derived
arrays; index rows complete and consistent (sizes, counts, min/max from the
stored dtype, sha256); the manifest's sample_count/total_size_bytes equal to
the realized output; the protocol floors; no constant, counter-like (step +1)
or duplicate primary sample; no sample with fewer than 500 distinct values or
a population stdev below 50 counts (the frozen idle-sensor regime); a dgravity population that actually uses the
upper bytes of int32.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "r2r_sikuliaq_dgs_at1m_raw_gravity_counts_i32"
PRIMARY = "at1m_dgravity_counts_i32"
LOG_NAME = b"grav_dgs_33_raw"
PARAM_BODY = (b"Log Name\tLog Time\t$head2, dgravity, dlong, dcross, dbeam, dtemp, dpressure, "
              b"detemp, rvcc, rve, ral, rax, status, check, latitude, longitude, speed, course, "
              b"datestamp")
FIRMWARE = {b"3.64"}
LICENSES = {
    "Creative Commons - Public Domain Mark 1.0",
    "Creative Commons - Public Domain Dedication CC0 1.0 Universal. "
    "https://creativecommons.org/publicdomain/zero/1.0/",
}


def die(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def is_digits(b: bytes) -> bool:
    return len(b) > 0 and all(48 <= c <= 57 for c in b)


def is_int(b: bytes) -> bool:
    return is_digits(b[1:]) if b[:1] == b"-" else is_digits(b)


def is_dec(b: bytes) -> bool:
    whole, dot, frac = b.partition(b".")
    return is_int(whole) and (not dot or is_digits(frac))


def valid_time(t: bytes) -> bool:
    if len(t) < 20 or t[-1:] != b"Z" or t[10:11] != b"T":
        return False
    d, clock = t[:10], t[11:-1]
    if not (is_digits(d[0:4]) and d[4:5] == b"-" and is_digits(d[5:7]) and d[7:8] == b"-"
            and is_digits(d[8:10])):
        return False
    hms, dot, frac = clock.partition(b".")
    if dot and not is_digits(frac):
        return False
    return (len(hms) == 8 and is_digits(hms[0:2]) and hms[2:3] == b":" and is_digits(hms[3:5])
            and hms[5:6] == b":" and is_digits(hms[6:8]))


def reparse(raw: bytes, where: str):
    vals: list[int] = []
    data_lines = malformed = non_operating = 0
    serial = model = param = False
    for line in raw.split(b"\n"):
        line = line.rstrip(b"\r")
        if not line:
            continue
        if line[:1] == b"#":
            key, sep, value = line[1:].strip().partition(b":")
            if sep and key == b"Serial Number":
                if value.strip() != b"33":
                    die(f"{where}: serial header {line!r}")
                serial = True
            elif sep and key == b"Model":
                if value.strip() != b"AT1-M":
                    die(f"{where}: model header {line!r}")
                model = True
            elif line[1:].strip().startswith(b"Log Name"):
                if line[1:].strip() != PARAM_BODY:
                    die(f"{where}: parameter header {line!r}")
                param = True
            continue
        data_lines += 1
        parts = line.split(b"\t")
        if len(parts) != 3 or parts[0] != LOG_NAME or not valid_time(parts[1]):
            malformed += 1
            continue
        tok = parts[2].split(b",")
        head = tok[0]
        head_ok = False
        if head.startswith(b"$AT1M_"):
            ver, sep, counter = head[6:].rpartition(b"_")
            if sep and ver and all(c == 46 or 48 <= c <= 57 for c in ver) and is_digits(counter):
                if ver not in FIRMWARE:
                    die(f"{where}: unknown firmware head {head!r}")
                head_ok = True
        if (not head_ok or len(tok) != 19 or not all(is_int(t) for t in tok[1:14])
                or not all(is_dec(t) for t in tok[14:18]) or not is_int(tok[18])):
            malformed += 1
            continue
        nums = [int(t) for t in tok[1:14]]
        if sum(nums[:11]) != nums[12]:
            malformed += 1
            continue
        if not -(1 << 31) <= nums[0] < (1 << 31):
            die(f"{where}: dgravity outside int32")
        status = int(tok[12])  # independent of nums[] indexing
        if status & 10 != 10:
            non_operating += 1
            continue
        vals.append(nums[0])
    if not (serial and model and param):
        die(f"{where}: missing serial/model/parameter header")
    valid = len(vals) + non_operating
    keep = (not (data_lines and malformed * 100 > data_lines)
            and not (valid and non_operating * 100 > valid)
            and len(vals) >= 1000 and min(vals) != max(vals))
    return keep, vals, non_operating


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
                  "element_size_bytes", "sample_size_bytes", "value_count"):
            if k not in r:
                die(f"index row lacks {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["endianness"], r["numeric_kind"]) != (
                DATASET_ID, PRIMARY, "little", "int"):
            die(f"bad index row {r['sample_path']}")
        if r["sample_path"] in by_path:
            die(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected: dict[str, tuple[bytes, list[int]]] = {}
    seen_hash: set[str] = set()
    n_members = 0
    nonop_kept = nonop_dropped = 0
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        bag = root / "downloads" / DATASET_ID / "bags" / f"{cruise}_{fileset}_gravimeter.tar.gz"
        root_prefix = f"{cruise}/{fileset}/"
        lic_seen = False
        with tarfile.open(bag, mode="r|gz") as tf:
            for m in tf:
                if not m.isfile():
                    continue
                rel = m.name[len(root_prefix):]
                if rel == "bag-info.txt":
                    text = tf.extractfile(m).read().decode("utf-8")
                    lic = [l.split(":", 1)[1].strip() for l in text.splitlines()
                           if l.startswith("R2R-License:")]
                    if lic != [src["license"]]:
                        die(f"{bag.name}: license line {lic}")
                    lic_seen = True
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
                keep, vals, n_nonop = reparse(raw, f"{cruise}/{rel}")
                if keep:
                    nonop_kept += n_nonop
                else:
                    nonop_dropped += n_nonop
                if len(vals) > 1 and all(b - a_ == 1 for a_, b in zip(vals, vals[1:])):
                    die(f"{cruise}/{rel}: counter-like series (step +1)")
                if keep:
                    blob = struct.pack(f"<{len(vals)}i", *vals)
                    h = hashlib.sha256(blob).hexdigest()
                    if h in seen_hash:
                        continue  # byte-identical duplicate: build drops it too
                    seen_hash.add(h)
                    name = f"{cruise}_{rel.rsplit('.', 1)[1]}"
                    expected[f"samples/{DATASET_ID}/{PRIMARY}/{name}.i32"] = (blob, vals)
        if not lic_seen:
            die(f"{bag.name}: no bag-info.txt")
    if n_members != len(pinned):
        die(f"read {n_members} members, pinned {len(pinned)}")
    if set(expected) != set(by_path):
        die(f"sample set differs: missing={sorted(set(expected) - set(by_path))[:3]} "
            f"extra={sorted(set(by_path) - set(expected))[:3]}")
    on_disk = {str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID / PRIMARY).iterdir()}
    if on_disk != set(expected) or len(list((root / "samples" / DATASET_ID).iterdir())) != 1:
        die("stray or missing files under samples/")

    total_bytes = 0
    counts = []
    gmin = gmax = 0
    outside16 = 0
    for path, (blob, vals) in expected.items():
        r = by_path[path]
        data = (root / path).read_bytes()
        if data != blob:
            die(f"byte mismatch {path}")
        if (r["bit_width"], r["element_size_bytes"], r["sample_size_bytes"], r["value_count"]) != (
                32, 4, len(data), len(vals)):
            die(f"index geometry mismatch {path}")
        stored = struct.unpack(f"<{len(data) // 4}i", data)
        if (r["sha256"] != hashlib.sha256(data).hexdigest() or r["min"] != min(stored)
                or r["max"] != max(stored)):
            die(f"index hash/min/max mismatch {path}")
        if min(vals) == max(vals) or len(set(vals)) < 500:
            die(f"degenerate sample {path}: {len(set(vals))} distinct values")
        if statistics.pstdev(vals) < 50:
            die(f"degenerate sample {path}: population stdev {statistics.pstdev(vals):.1f} < 50")
        counts.append(len(vals))
        total_bytes += len(data)
        gmin, gmax = min(gmin, min(vals)), max(gmax, max(vals))
        outside16 += sum(1 for x in vals if x < -32768 or x > 32767)
    s = series[PRIMARY]
    if (s["sample_count"], s["total_size_bytes"]) != (len(expected), total_bytes):
        die(f"manifest declares {s['sample_count']}/{s['total_size_bytes']} "
            f"but realized {len(expected)}/{total_bytes}")
    counts.sort()
    median = counts[len(counts) // 2]
    if (sum(counts) < 10000 and total_bytes < 100_000) or median < 1000:
        die(f"below floor values={sum(counts)} median={median}")
    if total_bytes > 1_000_000_000:
        die("primary output above 1 GB")
    if outside16 == 0:
        die("no value leaves the int16 range: int32 width would be hollow")
    print(json.dumps(dict(primary_samples=len(expected), primary_bytes=total_bytes,
                          primary_values=sum(counts), median_values=median, min=gmin, max=gmax,
                          values_outside_int16=outside16,
                          fraction_outside_int16=round(outside16 / sum(counts), 4),
                          members_checked=n_members,
                          non_operating_records_skipped_in_kept_files=nonop_kept,
                          non_operating_records_in_dropped_files=nonop_dropped), sort_keys=True))


if __name__ == "__main__":
    main()
