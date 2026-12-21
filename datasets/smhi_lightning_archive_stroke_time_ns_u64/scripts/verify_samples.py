#!/usr/bin/env python3
"""Independent verification of the SMHI stroke-time samples.

Separate implementation from build_samples.py: byte-level row parsing, own
proleptic-Gregorian days-from-civil arithmetic (no calendar/datetime for the
value), struct packing. Checks byte equality of every sample, every index
field, the skip/exclusion lists, the download inventory, the 256-ns lattice
of every stored value, the day bounds, manifest totals, floors and
degeneracy.
"""
import argparse
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "smhi_lightning_archive_stroke_time_ns_u64"
SERIES_ID = "stroke_time_ns_u64"
START = (2021, 3, 1)
END = (2026, 11, 30)
MIN_STROKES = 1000
NS = 1_000_000_000
DAY_NS = 86_400 * NS
HEADER = (
    b"version;year;month;day;hours;minutes;seconds;nanoseconds;lat;lon;peakCurrent;"
    b"multiplicity;numberOfSensors;degreesOfFreedom;ellipseAngle;semiMajorAxis;"
    b"semiMinorAxis;chiSquareValue;riseTime;peakToZeroTime;maxRateOfRise;"
    b"cloudIndicator;angleIndicator;signalIndicator;timingIndicator"
)

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print(f"FAIL: {msg}", file=sys.stderr)


def days_from_civil(y: int, m: int, d: int) -> int:
    """Days since 1970-01-01 (H. Hinnant's algorithm)."""
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def civil_from_days(z: int) -> tuple[int, int, int]:
    z += 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    d = doy - (153 * mp + 2) // 5 + 1
    m = mp + 3 if mp < 10 else mp - 9
    return (y + (m <= 2), m, d)


def to_int(b: bytes) -> int:
    if not b or any(c < 48 or c > 57 for c in b):
        raise ValueError(b)
    n = 0
    for c in b:
        n = n * 10 + (c - 48)
    return n


def decode(raw: bytes, ymd: tuple[int, int, int], label: str) -> list[int] | None:
    if not raw.endswith(b"\n"):
        fail(f"{label}: no final newline")
        return None
    lines = raw[:-1].split(b"\n")
    if lines[0] != HEADER:
        fail(f"{label}: header mismatch")
        return None
    base = days_from_civil(*ymd) * 86_400
    out = []
    for i, line in enumerate(lines[1:], start=2):
        f = line.split(b";")
        try:
            if len(f) != 25 or f[0] != b"0":
                raise ValueError("shape")
            y, mo, d, h, mi, s, ns = (to_int(x) for x in f[1:8])
        except ValueError:
            fail(f"{label}:{i}: unparsable row")
            return None
        if (y, mo, d) != ymd or h > 23 or mi > 59 or s > 59 or ns >= NS:
            fail(f"{label}:{i}: out-of-range time fields")
            return None
        out.append((base + h * 3600 + mi * 60 + s) * NS + ns)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    dl = Path(args.download_dir)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"

    # Download inventory (written by download.sh) must cover the pinned range.
    inv_path = dl / "download_inventory.tsv"
    inventory = {}
    for line in inv_path.read_text().splitlines()[1:]:
        date, rows, size, sha = line.split("\t")
        inventory[date] = (int(rows), int(size), sha)

    index = {}
    for line in index_path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["sample_path"] in index:
            fail(f"duplicate index row {row['sample_path']}")
        index[row["sample_path"]] = row

    expected_paths = set()
    skipped = []
    excluded = []
    counts = []
    total_bytes = 0
    total_values = 0
    lo, hi = days_from_civil(*START), days_from_civil(*END)
    if hi - lo + 1 != len(inventory):
        fail(f"inventory has {len(inventory)} days, range has {hi - lo + 1}")
    for z in range(lo, hi + 1):
        ymd = civil_from_days(z)
        date = "%04d-%02d-%02d" % ymd
        src = dl / date[:4] / f"{date}.csv"
        raw = src.read_bytes()
        if date not in inventory:
            fail(f"{date}: not in download inventory")
        elif inventory[date][1:] != (len(raw), hashlib.sha256(raw).hexdigest()):
            fail(f"{date}: local file differs from download inventory")
        values = decode(raw, ymd, date)
        if values is None:
            continue
        if date in inventory and inventory[date][0] != len(values):
            fail(f"{date}: row count {len(values)} != inventory {inventory[date][0]}")
        if len(values) < MIN_STROKES:
            skipped.append({"date": date, "strokes": len(values)})
            continue
        off = sum(1 for v in values if v % 256)
        if off:
            excluded.append({"date": date, "strokes": len(values), "off_lattice": off})
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{date}.bin"
        expected_paths.add(rel)
        want = b"".join(struct.pack("<Q", v) for v in values)
        path = data_root / rel
        if not path.is_file():
            fail(f"missing sample {rel}")
            continue
        got = path.read_bytes()
        if got != want:
            fail(f"{rel}: bytes differ from independent re-derivation")
            continue
        stored = [x[0] for x in struct.iter_unpack("<Q", got)]
        day0 = z * DAY_NS
        if any(v % 256 for v in stored):
            fail(f"{rel}: value off the 256-ns lattice")
        if min(stored) < day0 or max(stored) >= day0 + DAY_NS:
            fail(f"{rel}: value outside its UTC day")
        distinct = len(set(stored))
        if max(stored) == min(stored) or distinct < len(stored) // 2:
            fail(f"{rel}: degenerate ({distinct} distinct of {len(stored)})")
        row = index.get(rel)
        if row is None:
            fail(f"{rel}: no index row")
            continue
        expect_row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(got), "value_count": len(stored),
            "utc_date": date, "source_file": f"downloads/{DATASET_ID}/{date[:4]}/{date}.csv",
            "min": min(stored), "max": max(stored), "distinct_values": distinct,
            "order_inversions": sum(1 for i in range(1, len(stored)) if stored[i] < stored[i - 1]),
            "sha256": hashlib.sha256(got).hexdigest(),
        }
        if row != expect_row:
            diff = {k: (row.get(k), v) for k, v in expect_row.items() if row.get(k) != v}
            extra = set(row) - set(expect_row)
            fail(f"{rel}: index mismatch {diff} extra={sorted(extra)}")
        counts.append(len(stored))
        total_bytes += len(got)
        total_values += len(stored)

    if set(index) != expected_paths:
        fail(f"index rows differ from expected set: extra={sorted(set(index) - expected_paths)[:5]} missing={sorted(expected_paths - set(index))[:5]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.iterdir()}
    if on_disk != expected_paths:
        fail(f"sample directory differs from expected set: extra={sorted(on_disk - expected_paths)[:5]}")

    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if stats.get("skipped_below_min_strokes") != skipped:
        fail("build_stats skipped list differs")
    if stats.get("excluded_off_lattice") != excluded:
        fail("build_stats excluded list differs")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    else:
        s = series[0]
        if s.get("sample_count") != len(counts):
            fail(f"manifest sample_count {s.get('sample_count')} != realized {len(counts)}")
        if s.get("total_size_bytes") != total_bytes:
            fail(f"manifest total_size_bytes {s.get('total_size_bytes')} != realized {total_bytes}")

    counts.sort()
    n = len(counts)
    median = (counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2) if n else 0
    if total_values < 10_000 and total_bytes < 100_000:
        fail("below volume floor")
    if median < 1000:
        fail(f"median sample size {median} < 1000")
    if n < 20:
        fail(f"only {n} samples")
    print(f"verify samples={n} values={total_values} bytes={total_bytes} median={median} "
          f"skipped={len(skipped)} excluded={len(excluded)}")
    if failures:
        print(f"verify FAILED with {len(failures)} problem(s)", file=sys.stderr)
        sys.exit(1)
    print("verify OK")


if __name__ == "__main__":
    main()
