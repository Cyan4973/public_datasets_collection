#!/usr/bin/env python3
"""Independently re-derive and check the commaSteeringControl AUDI A3 samples.

Does not import the build script. The archive is read with a separate
central-directory + raw-DEFLATE reader (zlib, CRC32 checked) instead of
zipfile, the segment policy is re-implemented, and every sample file is
compared byte-for-byte with the re-derived payload. Also checks the index
fields, min/max from the stored doubles, finiteness, non-constancy, the
absence of stray files, and the manifest's sample_count/total_size_bytes.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "hf_comma_steering_control_audi_a3_lateral_dynamics_f64"
EXPECTED_HEADER = ("vEgo,aEgo,steeringAngleDeg,steeringPressed,steer,steerFiltered,latActive,"
                   "roll,t,latAccelSteeringAngle,latAccelDesired,latAccelLocalizer,epsFwVersion")
CHANNELS = {
    "lateral_accel_m_s2_f64": ("latAccelSteeringAngle", "latAccelDesired", "latAccelLocalizer"),
    "steer_command_f64": ("steer", "steerFiltered"),
}
MIN_ROWS = 500
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {message}")


def read_members(path: Path):
    """Yield (name, bytes) for every member, in central-directory order."""
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        tail_len = min(size, 65536 + 22)
        handle.seek(size - tail_len)
        tail = handle.read(tail_len)
        eocd = tail.rfind(b"PK\x05\x06")
        if eocd < 0:
            fail("no end-of-central-directory record")
        _, disk, cd_disk, n_disk, n_total, cd_size, cd_offset, _ = struct.unpack_from("<4s4H2IH", tail, eocd)
        if disk or cd_disk or n_disk != n_total or n_total == 0xFFFF or cd_offset == 0xFFFFFFFF:
            fail("multi-disk or ZIP64 archive not expected")
        handle.seek(cd_offset)
        directory = handle.read(cd_size)
        pos = 0
        entries = []
        for _ in range(n_total):
            if directory[pos:pos + 4] != b"PK\x01\x02":
                fail(f"bad central directory signature at {pos}")
            (_, _, _, flags, method, _, _, crc, csize, usize, nlen, elen, clen,
             _, _, _, local_offset) = struct.unpack_from("<4s6H3I5H2I", directory, pos)
            name = directory[pos + 46:pos + 46 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
            entries.append((name, flags, method, crc, csize, usize, local_offset))
            pos += 46 + nlen + elen + clen
        if pos != cd_size:
            fail("central directory size mismatch")
        for name, flags, method, crc, csize, usize, local_offset in entries:
            handle.seek(local_offset)
            local = handle.read(30)
            sig, _, _, lmethod, _, _, _, _, _, lnlen, lelen = struct.unpack("<4s5H3I2H", local)
            if sig != b"PK\x03\x04" or lmethod != method:
                fail(f"bad local header for {name}")
            lname = handle.read(lnlen).decode("utf-8" if flags & 0x800 else "cp437")
            if lname != name:
                fail(f"local/central name mismatch {lname!r} vs {name!r}")
            handle.seek(lelen, 1)
            compressed = handle.read(csize)
            if method != 8:
                fail(f"{name}: compression method {method}, expected DEFLATE")
            inflater = zlib.decompressobj(-15)
            data = inflater.decompress(compressed) + inflater.flush()
            if not inflater.eof or len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
                fail(f"{name}: inflate/CRC mismatch")
            yield name, data


def derive(text: str):
    """Return ({series_id: payload bytes}, '') or (None, reason)."""
    lines = text.splitlines()
    if not lines or lines[0] != EXPECTED_HEADER:
        fail(f"unexpected header {lines[:1]}")
    reader = csv.DictReader(io.StringIO(text))
    records = list(reader)
    if len(records) < MIN_ROWS:
        return None, "short"
    needed = [c for chans in CHANNELS.values() for c in chans]
    columns = {c: [] for c in needed}
    for rec in records:
        if None in rec or any(v is None for v in rec.values()):
            return None, "ragged"
        for c in needed:
            raw = rec[c].strip()
            if not raw:
                return None, "empty"
            try:
                value = float(raw)
            except ValueError:
                return None, "unparseable"
            if value != value or value in (math.inf, -math.inf):
                return None, "nonfinite"
            columns[c].append(value)
    out = {}
    for sid, chans in CHANNELS.items():
        payload = b"".join(struct.pack("<d", v) for c in chans for v in columns[c])
        words = {payload[i:i + 8] for i in range(0, len(payload), 8)}
        if len(words) < 2:
            return None, "constant"
        out[sid] = payload
    return out, ""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", required=True)
    parser.add_argument("--samples-dir", required=True)
    parser.add_argument("--index", required=True)
    parser.add_argument("--stats", required=True)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--manifest", default="")
    parser.add_argument("--expected-members", type=int, default=3500)
    args = parser.parse_args()
    data_root = Path(args.data_root).resolve()
    samples_dir = Path(args.samples_dir).resolve()

    index_rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key: dict[tuple[str, str], dict] = {}
    for row in index_rows:
        for key in INDEX_KEYS:
            if key not in row:
                fail(f"index row missing {key}: {row.get('sample_path')}")
        if (row["dataset_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["float_format"]) != (DATASET_ID, "float", 64, "little", 8, "ieee754"):
            fail(f"index row has wrong type fields: {row['sample_path']}")
        if row["series_id"] not in CHANNELS:
            fail(f"unknown series {row['series_id']}")
        segment = Path(row["sample_path"]).stem
        key = (row["series_id"], segment)
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = row

    expected_files: set[Path] = set()
    kept = 0
    dropped = {}
    members = 0
    for name, data in read_members(Path(args.archive)):
        members += 1
        match = re.fullmatch(r"AUDI_A3_3RD_GEN/(\d{5})\.csv", name)
        if not match:
            fail(f"unexpected member name {name!r}")
        segment = match.group(1)
        payloads, reason = derive(data.decode("utf-8"))
        if payloads is None:
            dropped[segment] = reason
            for sid in CHANNELS:
                if (sid, segment) in by_key or (samples_dir / sid / f"{segment}.bin").exists():
                    fail(f"dropped segment {segment} ({reason}) still has {sid} output")
            continue
        kept += 1
        for sid, payload in payloads.items():
            row = by_key.get((sid, segment))
            if row is None:
                fail(f"missing index row for {sid}/{segment}")
            path = (data_root / row["sample_path"]).resolve()
            if path != samples_dir / sid / f"{segment}.bin":
                fail(f"unexpected sample path {row['sample_path']}")
            stored = path.read_bytes()
            if stored != payload:
                fail(f"{sid}/{segment}: sample bytes differ from re-derived payload")
            count = len(stored) // 8
            if row["sample_size_bytes"] != len(stored) or row["value_count"] != count:
                fail(f"{sid}/{segment}: index size/count mismatch")
            if count % len(CHANNELS[sid]) or count < 1000:
                fail(f"{sid}/{segment}: value count {count} not channel-aligned or below 1000")
            values = struct.unpack(f"<{count}d", stored)
            if not all(math.isfinite(v) for v in values):
                fail(f"{sid}/{segment}: non-finite stored value")
            if row.get("min") != min(values) or row.get("max") != max(values):
                fail(f"{sid}/{segment}: index min/max differ from stored doubles")
            expected_files.add(path)
    if members != args.expected_members:
        fail(f"archive has {members} members, expected {args.expected_members}")
    if len(by_key) != len(expected_files):
        fail(f"index has {len(by_key)} rows, expected {len(expected_files)}")
    actual_files = {p.resolve() for sid in CHANNELS for p in (samples_dir / sid).glob("*")}
    stray = actual_files - expected_files
    if stray:
        fail(f"stray files in samples dir: {sorted(stray)[:5]}")
    if kept == 0:
        fail("no kept segments")

    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if stats.get("kept_segments") != kept or set(stats.get("dropped_segments", {})) != set(dropped):
        fail("ingest stats disagree with re-derived keep/drop sets")

    totals = {}
    for sid in CHANNELS:
        rows = [r for (s, _), r in by_key.items() if s == sid]
        totals[sid] = (len(rows), sum(r["sample_size_bytes"] for r in rows))
        # series-level degeneracy: distinct sample payload sizes are fine, but
        # the series must not be one repeated sample.
        if len(rows) < 2:
            fail(f"{sid}: fewer than 2 samples")
    if args.manifest:
        manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
        declared = {s["id"]: s for s in manifest.get("series", [])}
        for sid, (count, size) in totals.items():
            entry = declared.get(sid)
            if entry is None:
                fail(f"manifest lacks series {sid}")
            if entry.get("sample_count") != count or entry.get("total_size_bytes") != size:
                fail(f"manifest {sid}: declared {entry.get('sample_count')}/{entry.get('total_size_bytes')} "
                     f"!= realized {count}/{size}")
    print(json.dumps({"verify": "ok", "members": members, "kept": kept, "dropped": dropped,
                      "series": {k: {"samples": v[0], "bytes": v[1]} for k, v in totals.items()}},
                     sort_keys=True))


if __name__ == "__main__":
    sys.exit(main())
