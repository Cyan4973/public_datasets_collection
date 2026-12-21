#!/usr/bin/env python3
"""Independent verification of the BGM-3 raw-count samples.

Re-reads every pinned bag, re-parses each daily log with a separate,
regex-free byte-level parser, re-applies the same drop policy, and requires:
sample files byte-identical to the re-derived arrays; index rows complete and
consistent (sizes, counts, min/max from the stored dtype, sha256); the
manifest's sample_count/total_size_bytes equal to the realized output; the
protocol floors; no constant or duplicate primary sample; auxiliary status
arrays aligned one-to-one with the primary counts.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "r2r_sikuliaq_bgm3_marine_gravimeter_raw_counts_u16"
PRIMARY = "bgm3_raw_counts_u16"
AUX = "bgm3_status_code_u8"
SENSOR_LINE_BODY = b"Sensor: Gravimeter BGM-3, Serial Number: 222"
PARAM_BODY = b"Log_Name\tLog_Time\tInterface_Counter_period:Raw_Counts Status"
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


def valid_time(t: bytes) -> bool:
    # YYYY-MM-DDThh:mm:ss[.f+]Z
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


def reparse(raw: bytes):
    counts: list[int] = []
    status: list[int] = []
    data_lines = malformed = bad_pp = over = 0
    sensor_seen = param_seen = False
    for line in raw.split(b"\n"):
        line = line.rstrip(b"\r")
        if not line:
            continue
        if line[:1] == b"#":
            body = line[1:].strip()
            if body.startswith(b"Sensor:"):
                if body != SENSOR_LINE_BODY and b" ".join(body.split()) != SENSOR_LINE_BODY:
                    die(f"sensor header mismatch {line!r}")
                sensor_seen = True
            elif body.startswith(b"Log_Name"):
                if body != PARAM_BODY:
                    die(f"parameter header mismatch {line!r}")
                param_seen = True
            continue
        data_lines += 1
        parts = line.split(b"\t")
        if len(parts) != 3 or parts[0] != b"grav_bgm3_222" or not valid_time(parts[1]):
            malformed += 1
            continue
        f = parts[2]
        if not (len(f) == 12 and f[2:3] == b":" and f[9:10] == b" " and is_digits(f[0:2])
                and is_digits(f[3:9]) and is_digits(f[10:12])):
            malformed += 1
            continue
        if f[0:2] != b"04":
            bad_pp += 1
            continue
        c = int(f[3:9])
        if c > 0xFFFF:
            over += 1
            continue
        counts.append(c)
        status.append(int(f[10:12]))
    if not (sensor_seen and param_seen):
        die("missing sensor/parameter header")
    if bad_pp or over:
        keep = False
    elif data_lines and malformed * 100 > data_lines:
        keep = False
    elif len(counts) < 1000 or min(counts) == max(counts):
        keep = False
    else:
        keep = True
    return keep, counts, status


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_root
    manifest = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {PRIMARY, AUX}:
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
        if r["dataset_id"] != DATASET_ID or r["endianness"] != "little" or r["numeric_kind"] != "uint":
            die(f"bad index row {r['sample_path']}")
        if r["sample_path"] in by_path:
            die(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected = {}
    n_members = 0
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        bag = root / "downloads" / DATASET_ID / "bags" / f"{cruise}_{fileset}_gravimeter.tar.gz"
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
                    if lic != [src["license"]]:
                        die(f"{bag.name}: license line {lic}")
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
                keep, counts, status = reparse(raw)
                if keep:
                    name = f"{cruise}_{rel.rsplit('.', 1)[1]}"
                    expected[f"samples/{DATASET_ID}/{PRIMARY}/{name}.u16"] = (
                        struct.pack(f"<{len(counts)}H", *counts), counts)
                    expected[f"samples/{DATASET_ID}/{AUX}/{name}.u8"] = (bytes(status), status)
    if n_members != len(pinned):
        die(f"read {n_members} members, pinned {len(pinned)}")
    if set(expected) != set(by_path):
        die(f"sample set differs: missing={sorted(set(expected) - set(by_path))[:3]} "
            f"extra={sorted(set(by_path) - set(expected))[:3]}")
    on_disk = {str(p.relative_to(root)) for s in (PRIMARY, AUX)
               for p in (root / "samples" / DATASET_ID / s).iterdir()}
    if on_disk != set(expected):
        die("stray or missing files under samples/")

    hashes = set()
    totals = {PRIMARY: [0, 0], AUX: [0, 0]}
    prim_counts = []
    for path, (blob, vals) in expected.items():
        r = by_path[path]
        data = (root / path).read_bytes()
        if data != blob:
            die(f"byte mismatch {path}")
        width = 16 if r["series_id"] == PRIMARY else 8
        if (r["bit_width"], r["element_size_bytes"], r["sample_size_bytes"], r["value_count"]) != (
                width, width // 8, len(data), len(vals)):
            die(f"index geometry mismatch {path}")
        if r["sha256"] != hashlib.sha256(data).hexdigest() or r["min"] != min(vals) or r["max"] != max(vals):
            die(f"index hash/min/max mismatch {path}")
        if r["series_id"] == PRIMARY:
            if min(vals) == max(vals) or len(set(vals)) < 3:
                die(f"degenerate primary sample {path}")
            if r["sha256"] in hashes:
                die(f"duplicate primary sample {path}")
            hashes.add(r["sha256"])
            prim_counts.append(len(vals))
            aux = path.replace(f"/{PRIMARY}/", f"/{AUX}/").replace(".u16", ".u8")
            if by_path[aux]["value_count"] != len(vals):
                die(f"aux misaligned {aux}")
            if max(expected[aux][1]) > 99:
                die(f"status out of range {aux}")
        totals[r["series_id"]][0] += 1
        totals[r["series_id"]][1] += len(data)
    for sid, (n, b) in totals.items():
        if (series[sid]["sample_count"], series[sid]["total_size_bytes"]) != (n, b):
            die(f"manifest {sid} declares {series[sid]['sample_count']}/{series[sid]['total_size_bytes']}"
                f" but realized {n}/{b}")
    prim_counts.sort()
    median = prim_counts[len(prim_counts) // 2]
    if (sum(prim_counts) < 10000 and totals[PRIMARY][1] < 100_000) or median < 1000:
        die(f"below floor values={sum(prim_counts)} median={median}")
    if totals[PRIMARY][1] > 1_000_000_000:
        die("primary output above 1 GB")
    print(json.dumps(dict(primary_samples=totals[PRIMARY][0], primary_bytes=totals[PRIMARY][1],
                          primary_values=sum(prim_counts), median_values=median,
                          aux_samples=totals[AUX][0], aux_bytes=totals[AUX][1],
                          members_checked=n_members), sort_keys=True))


if __name__ == "__main__":
    main()
