#!/usr/bin/env python3
"""Independent verification of the UCAC4 RA samples.

Re-derives every sample from the pinned zone file by byte-strided slicing
(a different code path from build's struct unpacking), byte-compares it with
the emitted sample, and re-checks the structural invariants: pinned md5 and
size, RA in [0, 1296000000), RA non-decreasing, SPD inside the zone band,
non-constant series, index fields, and manifest sample_count/total_size_bytes.
No values are dropped or imputed by build, so verify accepts none missing.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "usno_ucac4_zone_star_ra_mas_i32"
SERIES_ID = "ucac4_zone_star_ra_mas_i32"
RB = 78
RA_LIMIT = 1_296_000_000
ZONE_MAS = 720_000


def le_i32(raw: bytes) -> array.array:
    arr = array.array("i")
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr


def column(buf: bytes, offset: int, n: int) -> bytes:
    out = bytearray(4 * n)
    for j in range(4):
        out[j::4] = buf[offset + j :: RB]
    return bytes(out)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--sources", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--data-root", required=True)
    a = p.parse_args()
    data_root = Path(a.data_root)

    lines = Path(a.sources).read_text(encoding="utf-8").splitlines()[1:]
    sources = []
    for line in lines:
        if line.strip():
            z, name, size, count, md5 = line.split("\t")
            sources.append((int(z), name, int(size), int(count), md5))

    index = [json.loads(l) for l in Path(a.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(index) != len(sources):
        fail(f"index has {len(index)} rows, sources.tsv pins {len(sources)}")
    by_file = {row["source_file"]: row for row in index}
    if len(by_file) != len(index):
        fail("duplicate source_file rows in index")

    total_values = 0
    total_bytes = 0
    counts = []
    for zone, name, size, count, md5 in sources:
        row = by_file.get(f"u4b/{name}")
        if row is None:
            fail(f"zone {name} missing from index")
        buf = (Path(a.downloads) / name).read_bytes()
        if len(buf) != size or len(buf) % RB:
            fail(f"{name}: size {len(buf)} != pinned {size}")
        if hashlib.md5(buf).hexdigest() != md5:
            fail(f"{name}: md5 mismatch")
        n = len(buf) // RB
        if n != count:
            fail(f"{name}: {n} records != pinned {count}")
        expected = column(buf, 0, n)
        spd = le_i32(column(buf, 4, n))
        lo, hi = (zone - 1) * ZONE_MAS, zone * ZONE_MAS
        if min(spd) < lo or max(spd) >= hi:
            fail(f"{name}: SPD outside zone band [{lo},{hi}): {min(spd)}..{max(spd)}")

        sample_path = data_root / row["sample_path"]
        got = sample_path.read_bytes()
        if got != expected:
            fail(f"{sample_path}: bytes differ from independently re-derived RA column")
        ra = le_i32(got)
        if ra[0] < 0 or ra[-1] >= RA_LIMIT:
            fail(f"{name}: RA outside [0,{RA_LIMIT})")
        if any(ra[i] > ra[i + 1] for i in range(n - 1)):
            fail(f"{name}: RA not non-decreasing")
        distinct = len(set(ra))
        if distinct < 2 or distinct < n // 2:
            fail(f"{name}: degenerate RA series (distinct={distinct} of {n})")
        checks = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(got),
            "value_count": n,
            "zone": zone,
            "source_md5": md5,
            "min": min(ra),
            "max": max(ra),
            "distinct_values": distinct,
            "sha256": hashlib.sha256(got).hexdigest(),
        }
        for key, val in checks.items():
            if row.get(key) != val:
                fail(f"{name}: index {key}={row.get(key)!r} expected {val!r}")
        if not row["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            fail(f"{name}: unexpected sample_path {row['sample_path']}")
        total_values += n
        total_bytes += len(got)
        counts.append(n)

    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in series_dir.glob("*.bin"))
    if on_disk != sorted(f"{s[1]}.bin" for s in sources):
        fail("sample directory contents differ from pinned zone list")

    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one series entry for the RA series")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail(
            f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
            f"!= realized {len(index)} / {total_bytes}"
        )
    counts.sort()
    m = len(counts)
    median = counts[m // 2] if m % 2 else (counts[m // 2 - 1] + counts[m // 2]) / 2
    if total_values < 10_000 or median < 1_000:
        fail(f"below floor: values={total_values} median={median}")
    print(
        f"verify_summary=ok samples={len(index)} values={total_values} bytes={total_bytes} "
        f"min_values={counts[0]} median_values={median} max_values={counts[-1]}"
    )


if __name__ == "__main__":
    main()
