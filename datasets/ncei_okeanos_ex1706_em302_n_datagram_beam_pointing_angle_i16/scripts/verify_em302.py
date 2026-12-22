#!/usr/bin/env python3
"""Independent verifier for ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16.

Re-decodes every pinned EX1706 .all.mb58.gz with gzip.GzipFile sequential
reads (multi-member aware, CRC checked) and a separate datagram reader that
does not import the build module, then checks every emitted sample byte for
byte, the index fields, stored-dtype statistics, the ingest stats, the
manifest totals, and rejects degenerate samples and series.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16"
SERIES_ID = "em302_n_beam_pointing_angle_i16"
MODEL = 302
NRX = 432


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def read_pins(path: Path) -> list[tuple[str, int, int]]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            cols = line.split("\t")
            out.append((cols[0], int(cols[1]), int(cols[4])))
    out.sort(key=lambda row: row[0][5:20])
    return out


def redecode(path: Path) -> tuple[bytes, int, int]:
    """Return (angle bytes LE int16, N ping count, ping-direction violations)."""
    angles = bytearray()
    pings = 0
    reversed_pings = 0
    with gzip.open(path, "rb") as handle:
        while True:
            head = handle.read(4)
            if not head:
                break
            if len(head) < 4:
                break  # incomplete trailing length field (tolerated, as in build)
            (size,) = struct.unpack("<I", head)
            if not 16 <= size <= (1 << 22):
                fail(f"{path.name}: datagram length {size}")
            body = handle.read(size)
            if len(body) < size:
                break  # incomplete trailing datagram (tolerated, as in build)
            if body[0] != 2 or body[-3] != 3:
                fail(f"{path.name}: STX/ETX framing")
            if sum(body[1:-3]) % 65536 != int.from_bytes(body[-2:], "little"):
                fail(f"{path.name}: checksum")
            if int.from_bytes(body[2:4], "little") != MODEL:
                fail(f"{path.name}: model")
            if body[1] != ord("N"):
                continue
            ntx = int.from_bytes(body[18:20], "little")
            nrx = int.from_bytes(body[20:22], "little")
            if nrx != NRX or size != 36 + 24 * ntx + 16 * nrx:
                fail(f"{path.name}: N geometry ntx={ntx} nrx={nrx} size={size}")
            first = 32 + 24 * ntx
            ping = [int.from_bytes(body[first + 16 * k : first + 16 * k + 2], "little", signed=True) for k in range(nrx)]
            if ping[0] <= ping[-1]:
                reversed_pings += 1
            angles += struct.pack(f"<{nrx}h", *ping)
            pings += 1
    return bytes(angles), pings, reversed_pings


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--stats", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--pins", type=Path, required=True)
    args = parser.parse_args()

    pins = read_pins(args.pins)
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    stats = json.loads(args.stats.read_text(encoding="utf-8"))
    per_file = {entry["source_file"]: entry for entry in stats["per_file"]}
    if len(rows) != len(pins):
        fail(f"{len(rows)} index rows for {len(pins)} pinned files")
    series_counts: dict[int, int] = {}
    total_bytes = 0
    total_reversed = 0
    total_pings = 0
    hashes = set()
    for (name, gz_bytes, inf_records), row in zip(pins, rows):
        if row["source_file"] != name:
            fail(f"index order: {row['source_file']} where {name} expected")
        for key, value in (
            ("dataset_id", DATASET_ID),
            ("series_id", SERIES_ID),
            ("numeric_kind", "int"),
            ("bit_width", 16),
            ("endianness", "little"),
            ("element_size_bytes", 2),
            ("role", "primary"),
        ):
            if row.get(key) != value:
                fail(f"{name}: index {key}={row.get(key)!r}")
        source = args.download_dir / name
        if source.stat().st_size != gz_bytes:
            fail(f"{name}: source size")
        expected, pings, reversed_pings = redecode(source)
        if pings == 0:
            fail(f"{name}: no N pings")
        if abs(pings - inf_records) > max(2, 0.01 * inf_records):
            fail(f"{name}: {pings} N pings vs {inf_records} .inf records")
        sample = args.data_root / row["sample_path"]
        payload = sample.read_bytes()
        if payload != expected:
            fail(f"{name}: sample bytes differ from independent decode")
        if row["sample_size_bytes"] != len(payload) or row["value_count"] != len(payload) // 2 or row["pings"] != pings:
            fail(f"{name}: index sizes/pings")
        if row["value_count"] != NRX * pings:
            fail(f"{name}: value_count != {NRX} x pings")
        digest = hashlib.sha256(payload).hexdigest()
        if row["sha256"] != digest or digest in hashes:
            fail(f"{name}: sha256 mismatch or duplicate payload")
        hashes.add(digest)
        counts: dict[int, int] = {}
        for (value,) in struct.iter_unpack("<h", payload):
            counts[value] = counts.get(value, 0) + 1
            series_counts[value] = series_counts.get(value, 0) + 1
        top = max(counts, key=lambda v: (counts[v], -v))
        derived = {
            "minimum": min(counts),
            "maximum": max(counts),
            "distinct_values": len(counts),
            "top_value": top,
            "top_value_fraction": round(counts[top] / row["value_count"], 6),
        }
        for key, value in derived.items():
            if row[key] != value:
                fail(f"{name}: index {key}={row[key]} but stored data gives {value}")
        if derived["distinct_values"] < 50 or derived["top_value_fraction"] > 0.5:
            fail(f"{name}: degenerate sample {derived}")
        if max(-derived["minimum"], derived["maximum"]) > 9000:
            fail(f"{name}: angle beyond +-90 degrees")
        if derived["minimum"] >= 0 or derived["maximum"] <= 0:
            fail(f"{name}: swath does not span both sides of nadir")
        if reversed_pings > 0.01 * pings:
            fail(f"{name}: {reversed_pings} of {pings} pings do not run port (+) to starboard (-)")
        report = per_file.get(name)
        if not report or report["n_pings"] != pings:
            fail(f"{name}: ingest stats disagree")
        total_bytes += len(payload)
        total_reversed += reversed_pings
        total_pings += pings
        print(f"{name}: ok pings={pings} values={row['value_count']} range=[{derived['minimum']},{derived['maximum']}] distinct={derived['distinct_values']}", flush=True)
    if len(series_counts) < 1000:
        fail(f"series has only {len(series_counts)} distinct values")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    entries = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(entries) != 1:
        fail("manifest series entry")
    entry = entries[0]
    if entry["sample_count"] != len(rows) or entry["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {entry['sample_count']}/{entry['total_size_bytes']} vs realized {len(rows)}/{total_bytes}")
    if stats["total_size_bytes"] != total_bytes or stats["sample_count"] != len(rows):
        fail("ingest stats totals")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1e9 bytes")
    print(
        f"verify ok: {len(rows)} samples, {total_pings} pings, {total_bytes} bytes, {len(series_counts)} distinct values, "
        f"{total_reversed} direction-reversed pings"
    )


if __name__ == "__main__":
    sys.exit(main())
