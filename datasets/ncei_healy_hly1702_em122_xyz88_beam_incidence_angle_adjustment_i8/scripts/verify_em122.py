#!/usr/bin/env python3
"""Independent verifier for ncei_healy_hly1702_em122_xyz88_beam_incidence_angle_adjustment_i8.

Re-decodes every pinned .all.mb58.gz with its own zlib-based streaming reader
(it does not import the build module), unpacks every XYZ88 beam entry with
struct.iter_unpack, and checks the emitted samples byte for byte, the index
fields and the stored-int8 statistics, the MB-System .inf ping counts, the
manifest totals, and degeneracy. Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "ncei_healy_hly1702_em122_xyz88_beam_incidence_angle_adjustment_i8"
SERIES_ID = "em122_xyz88_beam_incidence_angle_adjustment_i8"
EXPECTED_FILES = 24
MODEL = 122
SERIAL = 106
BEAMS = 432
BEAM = struct.Struct("<fffHBbBbh")  # field 5 = incidence angle adjustment (int8)
HEAD = struct.Struct("<HIIHHHHfHHfB3s")
MAX_EVENTS = 16
# Degeneracy floor. IBA (0.1 degree) is a narrow, smooth across-swath profile,
# so the HLY1901 QF thresholds (>= 32 distinct, range >= 50) do not apply per
# sample. Per sample: >= 3 distinct values, range >= 2 and no single value
# above 97 %. Across the realized family: >= 32 distinct values, range >= 50,
# median top-value share <= 50 % and at most 4 samples above 80 %.
MIN_DISTINCT = 3
MIN_RANGE = 2
MAX_TOP_FRACTION = 0.97
FAMILY_MIN_DISTINCT = 32
FAMILY_MIN_RANGE = 50
FAMILY_MAX_MEDIAN_TOP = 0.5
FAMILY_HIGH_TOP = 0.8
FAMILY_MAX_HIGH_TOP_SAMPLES = 4
INF_TOLERANCE_FRACTION = 0.01


def pinned_tables(build_module: Path) -> tuple[list[tuple[str, int]], dict[str, int]]:
    """Read the FILES and INFS tables textually from the build module (no import)."""
    text = build_module.read_text(encoding="utf-8")
    block = text.split("\nFILES = [", 1)[1].split("]", 1)[0]
    files = [(name, int(size)) for name, size in re.findall(r'\("([^"]+)",\s*(\d+)\)', block)]
    block = text.split("\nINFS = [", 1)[1].split("]", 1)[0]
    infs = {
        name[: -len(".inf")] + ".gz": int(records)
        for name, records in re.findall(r'\("([^"]+\.inf)",\s*\d+,\s*"[0-9a-f]{32}",\s*(\d+),\s*\d+\)', block)
    }
    return files, infs


def gz_chunks(path: Path):
    """Decompress (possibly multi-member) gzip with zlib; zlib checks each member's
    CRC32 and ISIZE, and a member left open at end of file is fatal."""
    with path.open("rb") as handle:
        decomp = zlib.decompressobj(31)
        pending = False
        while True:
            block = handle.read(1 << 22)
            if not block:
                break
            while block:
                pending = True
                out = decomp.decompress(block)
                if out:
                    yield out
                if decomp.eof:
                    block = decomp.unused_data
                    decomp = zlib.decompressobj(31)
                    pending = False
                else:
                    block = b""
        if pending:
            raise SystemExit(f"{path.name}: truncated gzip member")


def frame_ok(buf: bytearray, at: int) -> int:
    if at + 4 > len(buf):
        return -2
    length = int.from_bytes(buf[at : at + 4], "little")
    if not 19 <= length <= (1 << 24):
        return -1
    end = at + 4 + length
    if end > len(buf):
        return -2
    if buf[at + 4] != 2 or buf[end - 3] != 3:
        return -1
    if (sum(buf[at + 5 : end - 3]) & 0xFFFF) != int.from_bytes(buf[end - 2 : end], "little"):
        return -1
    return end


def decode(path: Path) -> tuple[bytes, int, int, int, int]:
    """Return (IBA bytes, ping count, invalid beams, invalid beams with IBA 0, unframed events)."""
    iba = bytearray()
    pings = 0
    invalid = 0
    invalid_zero = 0
    events = 0
    last = None
    last_counter = None
    buf = bytearray()
    at = 0
    resyncing = False
    chunks = gz_chunks(path)
    exhausted = False
    while True:
        end = frame_ok(buf, at)
        if end == -2 and not exhausted:
            nxt = next(chunks, None)
            if nxt is None:
                exhausted = True
            else:
                if at > (1 << 24):
                    del buf[:at]
                    at = 0
                buf += nxt
            continue
        if end < 0:
            if at >= len(buf) and exhausted:
                break
            if not resyncing:
                events += 1
                resyncing = True
            at += 1
            if at >= len(buf) and exhausted:
                break
            continue
        resyncing = False
        model = int.from_bytes(buf[at + 6 : at + 8], "little")
        if model != MODEL:
            raise SystemExit(f"{path.name}: model {model}")
        if buf[at + 5] == 0x58:
            head = HEAD.unpack_from(buf, at + 6)
            if head[4] != SERIAL or head[8] != BEAMS or end - at != 4 + 40 + 20 * BEAMS or head[9] > BEAMS:
                raise SystemExit(f"{path.name}: unexpected XYZ88 header {head[:10]} length {end - at}")
            stamp = (head[1], head[2])
            if last is not None and stamp < last:
                raise SystemExit(f"{path.name}: XYZ88 time decreases")
            if last_counter is not None and not 1 <= (head[3] - last_counter) % 65536 <= 32767:
                raise SystemExit(f"{path.name}: XYZ88 ping counter {last_counter} -> {head[3]}")
            last = stamp
            last_counter = head[3]
            beams = memoryview(buf)[at + 40 : at + 40 + 20 * BEAMS]
            for entry in BEAM.iter_unpack(beams):
                value = entry[5]
                iba.append(value & 0xFF)
                if entry[6] & 0x80:
                    invalid += 1
                    if value == 0:
                        invalid_zero += 1
            beams.release()
            pings += 1
        at = end
        if at >= len(buf) and exhausted:
            break
    if events > MAX_EVENTS:
        raise SystemExit(f"{path.name}: {events} unframed spans")
    return bytes(iba), pings, invalid, invalid_zero, events


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--stats", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--build-module", type=Path, required=True)
    args = parser.parse_args()

    files, inf_records = pinned_tables(args.build_module)
    if len(files) != EXPECTED_FILES or set(inf_records) != {name for name, _ in files}:
        raise SystemExit(f"expected {EXPECTED_FILES} pinned files with .inf pins, found {len(files)} / {len(inf_records)}")
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [row["source_file"] for row in rows] != [name for name, _ in files]:
        raise SystemExit("index rows do not follow the pinned file order")
    stats = json.loads(args.stats.read_text(encoding="utf-8"))
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    series = series[0]
    if (series["numeric_kind"], series["bit_width"]) != ("int", 8):
        raise SystemExit("manifest series must be int8")

    hashes = set()
    total = 0
    family_counts: dict[int, int] = {}
    top_fractions = []
    for (name, size), row in zip(files, rows):
        src = args.download_dir / name
        if src.stat().st_size != size:
            raise SystemExit(f"{name}: wrong source size")
        payload, pings, invalid, invalid_zero, events = decode(src)
        records = inf_records[name]
        if abs(pings - records) > max(2, INF_TOLERANCE_FRACTION * records):
            raise SystemExit(f"{name}: {pings} XYZ88 pings vs {records} .inf records")
        file_stats = next(f for f in stats["files"] if f["source_file"] == name)
        if len(file_stats["unframed_events"]) != events:
            raise SystemExit(f"{name}: {events} unframed spans vs {len(file_stats['unframed_events'])} recorded by build")
        sample = args.data_root / row["sample_path"]
        data = sample.read_bytes()
        if data != payload:
            raise SystemExit(f"{name}: emitted sample differs from independent decode")
        expect = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "sample_shape": [pings, BEAMS],
            "ping_count": pings,
            "invalid_beam_count": invalid,
            "invalid_beam_zero_count": invalid_zero,
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        for key, value in expect.items():
            if row.get(key) != value:
                raise SystemExit(f"{name}: index field {key}={row.get(key)!r} != {value!r}")
        if not row["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            raise SystemExit(f"{name}: unexpected sample path {row['sample_path']}")
        values = struct.unpack(f"<{len(data)}b", data)  # stored bytes as signed int8
        counts: dict[int, int] = {}
        for value in values:
            counts[value] = counts.get(value, 0) + 1
        present = sorted(counts)
        top = max(present, key=lambda v: (counts[v], -v))
        lo, hi = present[0], present[-1]
        recorded = (row["minimum"], row["maximum"], row["distinct_values"], row["top_value"], row["zero_count"])
        if recorded != (lo, hi, len(present), top, counts.get(0, 0)):
            raise SystemExit(f"{name}: index statistics {recorded} disagree with recomputed {(lo, hi, len(present), top)}")
        fraction = counts[top] / len(data)
        if abs(row["top_value_fraction"] - fraction) > 1e-6:
            raise SystemExit(f"{name}: top_value_fraction mismatch")
        if len(present) < MIN_DISTINCT or hi - lo < MIN_RANGE or fraction > MAX_TOP_FRACTION:
            raise SystemExit(f"{name}: degenerate IBA sample (distinct={len(present)} range={hi - lo} top_fraction={fraction:.3f})")
        if len(data) < 1000:
            raise SystemExit(f"{name}: sample below 1000 values")
        digest = expect["sha256"]
        if digest in hashes:
            raise SystemExit(f"{name}: duplicate sample")
        hashes.add(digest)
        total += len(data)
        top_fractions.append(fraction)
        for value, count in counts.items():
            family_counts[value] = family_counts.get(value, 0) + count
        print(
            f"{name}: ok pings={pings} values={len(data)} invalid={invalid} invalid_zero={invalid_zero} "
            f"min={lo} max={hi} distinct={len(present)} top={top}@{fraction:.4f} unframed={events}",
            flush=True,
        )

    family = sorted(family_counts)
    ordered = sorted(top_fractions)
    median_top = (ordered[(len(ordered) - 1) // 2] + ordered[len(ordered) // 2]) / 2
    high = sum(1 for f in top_fractions if f > FAMILY_HIGH_TOP)
    print(
        f"family: distinct={len(family)} range={family[0]}..{family[-1]} median_top_fraction={median_top:.4f} "
        f"samples_top_above_{FAMILY_HIGH_TOP}={high}"
    )
    if (
        len(family) < FAMILY_MIN_DISTINCT
        or family[-1] - family[0] < FAMILY_MIN_RANGE
        or median_top > FAMILY_MAX_MEDIAN_TOP
        or high > FAMILY_MAX_HIGH_TOP_SAMPLES
    ):
        raise SystemExit("family-level degeneracy floor not met")
    if stats["sample_count"] != len(rows) or stats["total_size_bytes"] != total:
        raise SystemExit("ingest stats totals disagree with verified samples")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        raise SystemExit(
            f"manifest totals ({series['sample_count']}, {series['total_size_bytes']}) != realized ({len(rows)}, {total})"
        )
    if total > 1_000_000_000:
        raise SystemExit("primary output above 1 GB")
    print(f"verify ok: {len(rows)} samples, {total} int8 IBA values")


if __name__ == "__main__":
    sys.exit(main())
