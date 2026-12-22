#!/usr/bin/env python3
"""Independent verification of the Endeavor Furuno DS-50 water-speed samples.

Re-reads every pinned bag and re-parses each SpeedLog-Furuno-VBW log with a
separate parser that splits bytes and uses no regex. It re-applies the same
acceptance rules: line shape, NMEA XOR checksum, 10 data fields, field 1 as
[-]d{1,3}.dd converted by string arithmetic (digits concatenated, no float),
status 'A' kept and 'V' skipped, int16 range, and whole files dropped for more
than 1% rejected lines, fewer than 1,000 values or a constant value. It
re-implements the same-date overlap rule on its own and then requires that:
- the sample files are byte-identical to the re-derived arrays;
- the index rows are complete and consistent (sizes, counts, sha256, and
  min/max from the stored int16);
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

DATASET_ID = "r2r_endeavor_furuno_ds50_doppler_speedlog_water_speed_centiknot_i16"
PRIMARY = "longitudinal_water_speed_centiknot_i16"
PREFIX = "data/SpeedLog-Furuno-VBW_"
LICENSES = {"Creative Commons - Public Domain Mark 1.0"}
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


def speed_text(f: bytes):
    neg = f[:1] == b"-"
    body = f[1:] if neg else f
    whole, dot, dec = body.partition(b".")
    if not dot or len(dec) != 2 or not digits(dec) or not digits(whole) or len(whole) > 3:
        return None
    v = int((whole + dec).decode("ascii"))   # 'ddd'+'dd' read as one integer
    return -v if neg else v


def reparse(raw: bytes, want_stamps: bool):
    """Return (ok_by_file_rules, values, stamp_set_or_None)."""
    vals: list[int] = []
    stamps = set() if want_stamps else None
    lines = rejected = 0
    xor_cache: dict[bytes, int] = {}
    for line in raw.split(b"\n"):
        line = line.rstrip(b"\r")
        if not line:
            continue
        lines += 1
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
        if fields[0] != b"VDVBW" or x != int(ck, 16) or len(fields) != 11:
            rejected += 1
            continue
        v = speed_text(fields[1])
        if v is None:
            rejected += 1
            continue
        if fields[3] == b"V":
            continue
        if fields[3] != b"A" or v < -32768 or v > 32767:
            rejected += 1
            continue
        vals.append(v)
        if stamps is not None:
            stamps.add((date[6:10], date[0:2], date[3:5], clock))
    ok = not (lines and rejected * 100 > lines) and len(vals) >= 1000 and min(vals) != max(vals)
    return ok, vals, stamps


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
    for k, v in (("role", "primary"), ("numeric_kind", "int"), ("bit_width", 16),
                 ("endianness", "little")):
        if s.get(k) != v:
            die(f"manifest series {k}={s.get(k)!r}")
    with (a.recipe_dir / "sources.tsv").open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    rank = {src["cruise_id"]: i for i, src in enumerate(sources)}
    pinned = {}
    by_date: dict[str, list[tuple[str, str]]] = {}
    with (a.recipe_dir / "files.tsv").open(newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            pinned[(r["cruise_id"], r["fileset_id"], r["member"])] = (int(r["size_bytes"]), r["md5"])
            by_date.setdefault(r["member"][len(PREFIX):len(PREFIX) + 8], []).append(
                (r["cruise_id"], r["member"]))
    if any(src["license"] not in LICENSES for src in sources):
        die("license other than PDM 1.0 pinned")
    if len({src["cruise_id"] for src in sources}) != len(sources):
        die("more than one bag per cruise pinned")
    multi = {k for v in by_date.values() if len(v) > 1 for k in v}

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count", "sha256", "min", "max"):
            if k not in r:
                die(f"index row lacks {k}: {r.get('sample_path')}")
        if r["dataset_id"] != DATASET_ID or r["series_id"] != PRIMARY or \
                r["endianness"] != "little" or r["numeric_kind"] != "int":
            die(f"bad index row {r['sample_path']}")
        if r["sample_path"] in by_path:
            die(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    good: dict[tuple[str, str], tuple[list[int], set | None]] = {}
    n_members = 0
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        bag = root / "downloads" / DATASET_ID / "bags" / f"{cruise}_{fileset}_speedlog.tar.gz"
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
                            fields.get("R2R-DeviceModel") != ["Furuno DS-50"] or \
                            fields.get("R2R-FormatID") != ["100165"] or \
                            fields.get("R2R-DeviceType") != ["speedlog"] or \
                            fields.get("R2R-CruiseID") != [cruise]:
                        die(f"{bag.name}: bag-info identity/license {fields}")
                    saw_info = True
                    continue
                if not rel.startswith("data/"):
                    continue
                key = (cruise, fileset, rel)
                if key not in pinned or not rel.startswith(PREFIX):
                    die(f"unpinned member {key}")
                raw = tf.extractfile(m).read()
                if (len(raw), hashlib.md5(raw).hexdigest()) != pinned[key]:
                    die(f"md5/size mismatch {key}")
                n_members += 1
                ok, vals, stamps = reparse(raw, (cruise, rel) in multi)
                if ok:
                    good[(cruise, rel)] = (vals, stamps)
        if not saw_info:
            die(f"{bag.name}: no bag-info.txt")
    if n_members != len(pinned):
        die(f"read {n_members} members, pinned {len(pinned)}")

    # Same-date overlap rule, re-implemented: biggest first, drop on any shared stamp.
    overlap_dropped = 0
    for date, members in by_date.items():
        live = [k for k in members if k in good]
        if len(live) < 2:
            continue
        live.sort(key=lambda k: (-len(good[k][0]), rank[k[0]], k[1]))
        taken: set = set()
        for k in live:
            st = good[k][1]
            if not taken.isdisjoint(st):
                del good[k]
                overlap_dropped += 1
            else:
                taken.update(st)

    expected = {}
    for (cruise, rel), (vals, _) in good.items():
        stamp = rel[len(PREFIX):-len(".Raw")]
        path = f"samples/{DATASET_ID}/{PRIMARY}/{cruise}_{stamp}.i16"
        expected[path] = (struct.pack(f"<{len(vals)}h", *vals), vals)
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
        stored = struct.unpack(f"<{len(data) // 2}h", data)
        if r["sha256"] != hashlib.sha256(data).hexdigest() or r["min"] != min(stored) or \
                r["max"] != max(stored):
            die(f"index hash/min/max mismatch {path}")
        if min(stored) == max(stored) or len(set(stored)) < 3:
            die(f"degenerate sample {path}")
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
                          members_checked=n_members, overlap_dropped=overlap_dropped),
                     sort_keys=True))


if __name__ == "__main__":
    main()
