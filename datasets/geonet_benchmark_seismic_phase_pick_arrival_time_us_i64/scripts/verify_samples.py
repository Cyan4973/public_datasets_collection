#!/usr/bin/env python3
"""Independent re-derivation of the GeoNet benchmark pick-time samples.

Different code path from build_samples.py: byte-level line splitting with a
regex that blanks quoted fields before splitting on commas (instead of the
csv module), datetime.fromisoformat + exact timedelta integer division
(instead of calendar.timegm + string fraction padding), struct packing
(instead of array). Checks byte equality of every sample, every index field,
header identity across years, the missing-value policy (empty cell -> drop,
counted), year +-1 day bounds, the download inventory (size + sha256),
manifest totals, floors and degeneracy, the sample_grid_fraction structure
statistic (P pick on its own trace's sample grid within 5 µs, recomputed with
Fraction arithmetic for the step), and that only the P series exists on disk.
"""
import argparse
import datetime as dt
import hashlib
import json
import re
import struct
import sys
import tomllib
from fractions import Fraction
from pathlib import Path

DATASET_ID = "geonet_benchmark_seismic_phase_pick_arrival_time_us_i64"
YEARS = list(range(2013, 2026))
SERIES = {"p_arrival_time_us_i64": b"trace_P_arrival_time"}
GRID_TOL_US = 5
EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
ONE_US = dt.timedelta(microseconds=1)
QUOTED = re.compile(rb'"[^"]*"')
STRICT = re.compile(rb"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z$")
FAILS = []


def fail(msg: str) -> None:
    FAILS.append(msg)
    print(f"FAIL: {msg}", file=sys.stderr)


def iso_us(raw: bytes) -> int:
    if not STRICT.match(raw):
        raise ValueError(f"non-conforming timestamp {raw!r}")
    text = raw.decode("ascii")
    leap = text[17:19] == "60"
    if leap:
        text = text[:17] + "59" + text[19:]
    t = dt.datetime.fromisoformat(text)
    us = (t - EPOCH) // ONE_US
    return us + 1_000_000 if leap else us


def split_row(line: bytes) -> list[bytes]:
    if b'"' in line:
        if line.count(b'"') % 2:
            raise ValueError("unbalanced quotes (embedded newline?)")
        line = QUOTED.sub(b"Q", line)
    return line.split(b",")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 24), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    download_dir = Path(args.download_dir)
    manifest = tomllib.loads(Path(args.manifest).read_text())

    pins = {}
    for line in (download_dir / "pins.txt").read_text().splitlines():
        y, _v, size, etag = line.split()
        pins[int(y)] = (int(size), etag)
    inv = {}
    for line in (download_dir / "download_inventory.tsv").read_text().splitlines()[1:]:
        f = line.split("\t")
        inv[int(f[0])] = f
    if sorted(pins) != YEARS or sorted(inv) != YEARS:
        fail("pins/inventory do not cover 2013..2025")

    index = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_key = {(r["series_id"], r["year"]): r for r in index}
    if len(by_key) != len(index) or len(index) != len(YEARS) * len(SERIES) or len(index) != 13:
        fail(f"index has {len(index)} rows, expected 13")
    if any(r["series_id"] != "p_arrival_time_us_i64" for r in index):
        fail("index contains a series other than p_arrival_time_us_i64")
    if [s["id"] for s in manifest["series"]] != ["p_arrival_time_us_i64"]:
        fail("manifest must declare exactly the p_arrival_time_us_i64 series")
    sroot = data_root / "samples" / DATASET_ID
    extra = sorted(x.name for x in sroot.iterdir() if x.name != "p_arrival_time_us_i64")
    if extra:
        fail(f"unexpected entries under samples/{DATASET_ID}/: {extra}")

    ref_header = None
    for year in YEARS:
        path = download_dir / f"metadata_events_{year}.csv"
        size = path.stat().st_size
        if size != pins[year][0] or str(size) != inv[year][2]:
            fail(f"{path.name}: size {size} differs from pin/inventory")
        if sha256_file(path) != inv[year][3]:
            fail(f"{path.name}: sha256 differs from inventory")
        lines = path.read_bytes().split(b"\n")
        if lines[-1] != b"":
            fail(f"{path.name}: no final newline")
        lines.pop()
        header = lines[0].split(b",")
        if ref_header is None:
            ref_header = header
            if len(header) != 63:
                fail(f"header has {len(header)} columns, expected 63")
        elif header != ref_header:
            fail(f"{path.name}: header differs from the 2013 header")
        lo = int((dt.datetime(year, 1, 1, tzinfo=dt.timezone.utc) - dt.timedelta(days=1) - EPOCH) // ONE_US)
        hi = int((dt.datetime(year + 1, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(days=1) - EPOCH) // ONE_US)
        cols = {sid: header.index(name) for sid, name in SERIES.items()}
        c_start = header.index(b"trace_start_time")
        c_rate = header.index(b"trace_sampling_rate_Hz")
        on_grid = {sid: 0 for sid in SERIES}
        values = {sid: [] for sid in SERIES}
        empty = {sid: 0 for sid in SERIES}
        for n, line in enumerate(lines[1:], start=2):
            try:
                fields = split_row(line)
            except ValueError as exc:
                fail(f"{path.name}:{n}: {exc}")
                break
            if len(fields) != 63:
                fail(f"{path.name}:{n}: {len(fields)} fields")
                break
            for sid, c in cols.items():
                raw = fields[c]
                if not raw:
                    empty[sid] += 1
                    continue
                try:
                    v = iso_us(raw)
                except ValueError as exc:
                    fail(f"{path.name}:{n}: {exc}")
                    continue
                if not (lo <= v < hi):
                    fail(f"{path.name}:{n}: {raw!r} outside {year} +-1 day")
                values[sid].append(v)
                try:
                    start = iso_us(fields[c_start])
                    step = round(Fraction(1_000_000) / Fraction(fields[c_rate].decode("ascii")))
                except (ValueError, ZeroDivisionError) as exc:
                    fail(f"{path.name}:{n}: grid fields: {exc}")
                    continue
                rem = (v - start) % step
                if min(rem, step - rem) <= GRID_TOL_US:
                    on_grid[sid] += 1
        rows = len(lines) - 1
        for sid, v in values.items():
            r = by_key.get((sid, year))
            if r is None:
                fail(f"missing index row {sid} {year}")
                continue
            want = struct.pack(f"<{len(v)}q", *v)
            sample = data_root / r["sample_path"]
            got = sample.read_bytes()
            if got != want:
                fail(f"{r['sample_path']}: bytes differ from independent re-derivation")
            nd = len(set(v))
            expect = {
                "dataset_id": DATASET_ID, "numeric_kind": "int", "bit_width": 64, "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": 8 * len(v), "value_count": len(v),
                "source_file": path.name, "source_column": SERIES[sid].decode(), "source_rows": rows,
                "dropped_empty": empty[sid], "min": min(v), "max": max(v), "distinct_values": nd,
                "exact_duplicates": len(v) - nd, "adjacent_repeats": sum(1 for a, b in zip(v, v[1:]) if a == b),
                "sha256": hashlib.sha256(want).hexdigest(),
                "sample_grid_fraction": round(on_grid[sid] / len(v), 6),
                "sample_path": f"samples/{DATASET_ID}/{sid}/{year}.bin",
            }
            for k, e in expect.items():
                if r.get(k) != e:
                    fail(f"{sid} {year}: index {k}={r.get(k)!r}, expected {e!r}")
            if len(v) != rows - empty[sid]:
                fail(f"{sid} {year}: values + dropped != rows")
            if len(v) < 1000:
                fail(f"{sid} {year}: only {len(v)} values")
            if nd < 2 or nd < 0.5 * len(v):
                fail(f"{sid} {year}: degenerate ({nd} distinct of {len(v)})")
            if max(v) - min(v) < 180 * 86_400 * 1_000_000:
                fail(f"{sid} {year}: spans less than 180 days")
            print(f"ok {sid} {year}: values={len(v)} dropped_empty={empty[sid]} distinct={nd} sample_grid={on_grid[sid] / len(v):.6f}")

    for s in manifest["series"]:
        sid = s["id"]
        rs = [r for r in index if r["series_id"] == sid]
        if s["sample_count"] != len(rs):
            fail(f"manifest {sid} sample_count {s['sample_count']} != {len(rs)}")
        total = sum(r["sample_size_bytes"] for r in rs)
        if s["total_size_bytes"] != total:
            fail(f"manifest {sid} total_size_bytes {s['total_size_bytes']} != {total}")
        on_disk = sum((data_root / r["sample_path"]).stat().st_size for r in rs)
        if on_disk != total:
            fail(f"{sid}: files on disk {on_disk} != index {total}")
        sdir = data_root / "samples" / DATASET_ID / sid
        if len(list(sdir.glob("*.bin"))) != len(rs):
            fail(f"{sid}: stray sample files")
    prim = [r for r in index if any(s["id"] == r["series_id"] and s["role"] == "primary" for s in manifest["series"])]
    counts = sorted(r["value_count"] for r in prim)
    total_values = sum(counts)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if total_values < 10_000 or median < 1000:
        fail(f"floor: total {total_values}, median {median}")
    print(f"primary samples={len(prim)} values={total_values} median={median} bytes={8 * total_values}")
    if FAILS:
        sys.exit(f"verify FAILED with {len(FAILS)} problems")
    print("verify OK")


if __name__ == "__main__":
    main()
