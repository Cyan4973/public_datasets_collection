#!/usr/bin/env python3
"""Independent verification of the HOVL continuous-gravity float64 samples.

Re-derives every hourly sample from the local zips with a byte-level regex
reader and exact integer microGal arithmetic (value = micro / 1000, which
Python rounds correctly, as float() does for the decimal text), re-applies the
same row/hour policy as the build (6 comma fields, timestamp + 3-decimal
gravity token; then, in order: >= 1,000 valid rows; fewer than 20 forward
timestamp gaps > 5 s; modal value share < 0.80), and checks
sample bytes, index fields, exclusion counts, manifest totals, floors and
degeneracy.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import struct
import sys
import tomllib
import zipfile
from collections import Counter
from pathlib import Path

YEARS = (2015, 2016, 2018)
ROW = re.compile(
    rb"[ \t]*((?:\d\d/\d\d/\d{4}|\d\d-\d\d-\d\d) \d\d:\d\d:\d\d(?:\.\d+)?)[ \t]*,"
    rb" *(-?)(\d+)\.(\d{3}),[^,]*,[^,]*,[^,]*,[^,]*"
)
ROW5 = re.compile(  # Jan 2018 variant: no comma between timestamp and gravity
    rb"[ \t]*(\d\d-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) +(-?)(\d+)\.(\d{3}),[^,]*,[^,]*,[^,]*,[^,]*"
)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


EPOCH = datetime.datetime(1970, 1, 1)


def epoch_seconds(ts: bytes) -> float:
    text = ts.decode("ascii")
    whole, _, frac = text.partition(".")
    fmt = "%m/%d/%Y %H:%M:%S" if "/" in whole else "%m-%d-%y %H:%M:%S"
    dt = datetime.datetime.strptime(whole, fmt)
    return (dt - EPOCH).total_seconds() + (int(frac) / 10 ** len(frac) if frac else 0.0)


def forward_gaps(times: list[float]) -> int:
    return sum(1 for i in range(1, len(times)) if times[i] - times[i - 1] > 5.0)


def derive(raw: bytes) -> tuple[list[int], list[float]]:
    micros = []
    times = []
    for line in raw.split(b"\n"):
        if line.endswith(b"\r"):
            line = line[:-1]
        m = ROW.fullmatch(line) or ROW5.fullmatch(line)
        if m is None:
            continue
        ts, sign, whole, frac = m.groups()
        micro = int(whole) * 1000 + int(frac)
        micros.append(-micro if sign else micro)
        times.append(epoch_seconds(ts))
    return micros, times


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe)
    data_root = Path(args.data_root)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    dataset_id = manifest["dataset_id"]
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1:
        fail("expected exactly one primary series")
    series = series[0]
    series_id = series["id"]
    downloads = data_root / "downloads" / dataset_id

    status = {}
    for line in (downloads / "download_status.tsv").read_text(encoding="utf-8").splitlines()[1:]:
        name, size, digest = line.split("\t")
        status[name] = (int(size), digest)
    pinned = {r["local_path"].rsplit("/", 1)[-1]: r for r in manifest["resources"]}

    index = [json.loads(l) for l in (data_root / "index" / dataset_id / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_stem = {r["hour_stem"]: r for r in index}
    if len(by_stem) != len(index):
        fail("duplicate hour_stem in index")

    seen = set()
    hashes = set()
    excluded = Counter()
    total_values = 0
    for year in YEARS:
        zname = f"HOVL_{year}.zip"
        zpath = downloads / zname
        res = pinned[zname]
        if zpath.stat().st_size != res["size_bytes"] or status[zname][0] != res["size_bytes"]:
            fail(f"{zname}: size mismatch against manifest")
        h = hashlib.md5()
        s = hashlib.sha256()
        with zpath.open("rb") as fh:
            while block := fh.read(8 << 20):
                h.update(block)
                s.update(block)
        if h.hexdigest() != res["md5"] or s.hexdigest() != status[zname][1]:
            fail(f"{zname}: checksum mismatch")
        with zipfile.ZipFile(zpath) as z:
            members = []
            for info in z.infolist():
                parts = info.filename.split("/")
                if len(parts) == 3 and parts[2].endswith(".csv") and parts[0] == f"HOVL_{year}":
                    members.append((parts[2][:-4], info.filename))
            members.sort()
            for stem, member in members:
                micros, times = derive(z.read(member))
                if len(micros) < 1000:
                    excluded["short"] += 1
                    if stem in by_stem:
                        fail(f"{member}: short hour present in index")
                    continue
                gaps = forward_gaps(times)
                if gaps >= 20:
                    excluded["fragmented"] += 1
                    if stem in by_stem:
                        fail(f"{member}: fragmented hour ({gaps} gaps > 5 s) present in index")
                    continue
                if Counter(micros).most_common(1)[0][1] * 5 >= 4 * len(micros):
                    excluded["fill"] += 1
                    if stem in by_stem:
                        fail(f"{member}: fill hour present in index")
                    continue
                row = by_stem.get(stem)
                if row is None:
                    fail(f"{member}: kept hour missing from index")
                expected = struct.pack(f"<{len(micros)}d", *(m / 1000 for m in micros))
                sample = data_root / row["sample_path"]
                actual = sample.read_bytes()
                if actual != expected:
                    fail(f"{member}: sample bytes differ from independent derivation")
                values = struct.unpack(f"<{len(micros)}d", actual)
                checks = {
                    "dataset_id": dataset_id, "series_id": series_id, "numeric_kind": "float",
                    "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                    "element_size_bytes": 8, "sample_size_bytes": len(actual),
                    "value_count": len(micros), "year": year, "source_member": member,
                    "min": min(values), "max": max(values),
                    "sample_sha256": hashlib.sha256(actual).hexdigest(),
                    "gap_count_gt_5s": gaps,
                }
                for key, want in checks.items():
                    if row.get(key) != want:
                        fail(f"{member}: index {key}={row.get(key)!r} expected {want!r}")
                if len(set(micros)) < 2:
                    fail(f"{member}: constant sample")
                if row["sample_sha256"] in hashes:
                    fail(f"{member}: byte-identical duplicate sample")
                hashes.add(row["sample_sha256"])
                seen.add(stem)
                total_values += len(micros)
    if seen != set(by_stem):
        fail(f"index rows without a source hour: {sorted(set(by_stem) - seen)[:5]}")

    stats = json.loads((data_root / "filtered" / dataset_id / "ingest_stats.json").read_text(encoding="utf-8"))
    if any(stats["totals"].get(f"hours_excluded_{k}", 0) != excluded[k] for k in ("short", "fragmented", "fill")):
        fail(f"exclusion counts differ: verify={dict(excluded)} build={stats['totals']}")

    total_bytes = sum(r["sample_size_bytes"] for r in index)
    sizes = sorted(r["value_count"] for r in index)
    median = sizes[len(sizes) // 2]
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    if total_values < 10000 or median < 1000 or total_bytes > 1_000_000_000:
        fail(f"floor/cap violated: values={total_values} median={median} bytes={total_bytes}")
    years_kept = Counter(r["year"] for r in index)
    if set(years_kept) != set(YEARS):
        fail(f"claimed station-years not all realized: {dict(years_kept)}")
    print(
        f"verify=ok samples={len(index)} values={total_values} bytes={total_bytes} "
        f"median_values={median} excluded={dict(excluded)} per_year={dict(sorted(years_kept.items()))}"
    )


if __name__ == "__main__":
    main()
