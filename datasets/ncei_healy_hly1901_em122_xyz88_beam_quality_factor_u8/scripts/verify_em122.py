#!/usr/bin/env python3
"""Independent verifier for ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8.

Re-decodes every pinned .all.mb58.gz with its own zlib-based streaming reader
(it does not import the build module), unpacks every XYZ88 beam entry with
struct.iter_unpack, and checks the emitted samples byte for byte, the index
fields and statistics, the manifest totals, and degeneracy. Standard library.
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

DATASET_ID = "ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8"
SERIES_ID = "em122_xyz88_beam_quality_factor_u8"
MODEL = 122
SERIAL = 106
BEAMS = 432
BEAM = struct.Struct("<fffHBbBbh")
HEAD = struct.Struct("<HIIHHHHfHHfB3s")
MAX_EVENTS = 16
# Degeneracy thresholds for one sample.
MIN_DISTINCT = 32
MIN_RANGE = 50
MAX_TOP_FRACTION = 0.5


def pinned_files(build_module: Path) -> list[tuple[str, int]]:
    """Read the FILES table textually from the build module (no import)."""
    text = build_module.read_text(encoding="utf-8")
    block = text.split("FILES = [", 1)[1].split("]", 1)[0]
    return [(name, int(size)) for name, size in re.findall(r'\("([^"]+)",\s*(\d+)\)', block)]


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


def decode(path: Path) -> tuple[bytes, int, int, int]:
    """Return (QF bytes, ping count, invalid beams, unframed events)."""
    qf = bytearray()
    pings = 0
    invalid = 0
    events = 0
    last = None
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
            if head[4] != SERIAL or head[8] != BEAMS or end - at != 4 + 40 + 20 * BEAMS:
                raise SystemExit(f"{path.name}: unexpected XYZ88 header {head[:10]} length {end - at}")
            stamp = (head[1], head[2])
            if last is not None and stamp < last:
                raise SystemExit(f"{path.name}: XYZ88 time decreases")
            last = stamp
            beams = memoryview(buf)[at + 40 : at + 40 + 20 * BEAMS]
            for entry in BEAM.iter_unpack(beams):
                qf.append(entry[4])
                if entry[6] & 0x80:
                    invalid += 1
            beams.release()
            pings += 1
        at = end
        if at >= len(buf) and exhausted:
            break
    if events > MAX_EVENTS:
        raise SystemExit(f"{path.name}: {events} unframed spans")
    return bytes(qf), pings, invalid, events


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--stats", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--build-module", type=Path, required=True)
    args = parser.parse_args()

    files = pinned_files(args.build_module)
    if len(files) != 22:
        raise SystemExit(f"expected 22 pinned files, found {len(files)}")
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [row["source_file"] for row in rows] != [name for name, _ in files]:
        raise SystemExit("index rows do not follow the pinned file order")
    stats = json.loads(args.stats.read_text(encoding="utf-8"))
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    series = series[0]

    hashes = set()
    total = 0
    for (name, size), row in zip(files, rows):
        src = args.download_dir / name
        if src.stat().st_size != size:
            raise SystemExit(f"{name}: wrong source size")
        payload, pings, invalid, events = decode(src)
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
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "sample_shape": [pings, BEAMS],
            "ping_count": pings,
            "invalid_beam_count": invalid,
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        for key, value in expect.items():
            if row.get(key) != value:
                raise SystemExit(f"{name}: index field {key}={row.get(key)!r} != {value!r}")
        if not row["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            raise SystemExit(f"{name}: unexpected sample path {row['sample_path']}")
        counts = [0] * 256
        for value in set(data):
            counts[value] = data.count(bytes([value]))
        present = [v for v in range(256) if counts[v]]
        top = max(range(256), key=lambda v: (counts[v], -v))
        lo, hi = present[0], present[-1]
        if (row["minimum"], row["maximum"], row["distinct_values"], row["top_value"]) != (lo, hi, len(present), top):
            raise SystemExit(f"{name}: index statistics disagree with recomputed values")
        fraction = counts[top] / len(data)
        if len(present) < MIN_DISTINCT or hi - lo < MIN_RANGE or fraction > MAX_TOP_FRACTION:
            raise SystemExit(f"{name}: degenerate QF sample (distinct={len(present)} range={hi - lo} top_fraction={fraction:.3f})")
        if len(data) < 1000:
            raise SystemExit(f"{name}: sample below 1000 values")
        digest = expect["sha256"]
        if digest in hashes:
            raise SystemExit(f"{name}: duplicate sample")
        hashes.add(digest)
        total += len(data)
        print(f"{name}: ok pings={pings} values={len(data)} invalid={invalid} min={lo} max={hi} distinct={len(present)} top={top}@{fraction:.4f} unframed={events}", flush=True)

    if stats["sample_count"] != len(rows) or stats["total_size_bytes"] != total:
        raise SystemExit("ingest stats totals disagree with verified samples")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        raise SystemExit(
            f"manifest totals ({series['sample_count']}, {series['total_size_bytes']}) != realized ({len(rows)}, {total})"
        )
    if total > 1_000_000_000:
        raise SystemExit("primary output above 1 GB")
    print(f"verify ok: {len(rows)} samples, {total} uint8 QF values")


if __name__ == "__main__":
    sys.exit(main())
