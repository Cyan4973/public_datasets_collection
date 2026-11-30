#!/usr/bin/env python3
"""Independent verification for nyu_dublin2015_riegl_fwf_lidar_waveform_u8.

Re-derives every sample from the downloaded raw-deflate members without
importing fwf.py: re-inflates and CRC-checks both members, re-parses the LAS
1.3 point records with struct.iter_unpack, re-checks waveform packet
descriptors and exact byte coverage of the WDP payload, re-derives the uint8
codes as the low bytes of the little-endian 16-bit words while requiring every
high byte to be zero (no code above 255), and compares byte-for-byte with the
emitted samples, the index and the manifest totals. Rejects constant,
near-constant or duplicated samples.
"""
from __future__ import annotations

import csv
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from collections import Counter
from pathlib import Path

DATASET_ID = "nyu_dublin2015_riegl_fwf_lidar_waveform_u8"
SERIES_ID = "riegl_q680i_lowpower_return_waveform_u8"
POINT = struct.Struct("<iiiHBBbBHdBQIffff")
MIN_VALUES_PER_SAMPLE = 1_000_000
MAX_MODE_SHARE = 0.40
MIN_DISTINCT = 64


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def inflate(path: Path, csize: int, usize: int, crc: str) -> bytes:
    raw = path.read_bytes()
    if len(raw) != csize:
        fail(f"{path.name}: {len(raw)} compressed bytes, expected {csize}")
    data = zlib.decompress(raw, -15)
    if len(data) != usize or format(zlib.crc32(data), "08x") != crc:
        fail(f"{path.name}: inflated size/CRC32 mismatch")
    return data


def expected_codes(wdp: bytes, las: bytes, sid: str) -> tuple[bytes, int]:
    if wdp[2:11] != b"LASF_Spec" or int.from_bytes(wdp[18:20], "little") != 65535:
        fail(f"{sid}: WDP header is not the LASF_Spec 65535 EVLR")
    if int.from_bytes(wdp[20:28], "little") != len(wdp) - 60:
        fail(f"{sid}: WDP EVLR length mismatch")
    if las[0:4] != b"LASF" or las[24:26] != b"\x01\x03" or las[104] != 4:
        fail(f"{sid}: LAS is not version 1.3 point format 4")
    header_size = int.from_bytes(las[94:96], "little")
    off_points = int.from_bytes(las[96:100], "little")
    n_vlr = int.from_bytes(las[100:104], "little")
    n_points = int.from_bytes(las[107:111], "little")
    if (len(las) - off_points) != n_points * POINT.size:
        fail(f"{sid}: LAS point block size mismatch")
    wpd = {}
    p = header_size
    for _ in range(n_vlr):
        rid = int.from_bytes(las[p + 18:p + 20], "little")
        rlen = int.from_bytes(las[p + 20:p + 22], "little")
        if las[p + 2:p + 11] == b"LASF_Spec" and 100 <= rid <= 354:
            wpd[rid - 99] = struct.unpack("<BBIIdd", las[p + 54:p + 54 + rlen])
        p += 54 + rlen
    spans = {}
    for rec in POINT.iter_unpack(memoryview(las)[off_points:]):
        di, offset, size = rec[10], rec[11], rec[12]
        if di == 0 and offset == 0 and size == 0:
            continue  # LAS 1.3: descriptor index 0 = point carries no waveform
        bps, comp, nsamp, spacing, gain, offs = wpd.get(di, (0, 0, 0, 0, 0.0, 0.0))
        if bps != 16 or comp != 0 or spacing != 1000 or gain != 1.0 or offs != 0.0 or size != 2 * nsamp or nsamp == 0:
            fail(f"{sid}: point references invalid descriptor {di} size {size}")
        if spans.setdefault(offset, size) != size:
            fail(f"{sid}: inconsistent packet size at {offset}")
    starts = sorted(spans)
    if starts[0] != 60 or starts[-1] + spans[starts[-1]] != len(wdp):
        fail(f"{sid}: packets do not span the WDP payload")
    if any(a + spans[a] != b for a, b in zip(starts, starts[1:])):
        fail(f"{sid}: gap or overlap between waveform packets")
    if sum(spans.values()) != len(wdp) - 60:
        fail(f"{sid}: packet bytes do not sum to the payload")
    payload = wdp[60:]
    if payload[1::2].count(0) != len(payload) // 2:
        fail(f"{sid}: a 16-bit digitizer code exceeds 255")
    return payload[0::2], len(spans)


def main() -> None:
    data_dir = Path(sys.argv[1])
    recipe_dir = Path(sys.argv[2])
    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    pairs: dict[str, dict] = {}
    for r in rows:
        pairs.setdefault(r["sample_id"], {})[r["kind"]] = r
    index_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {row["sample_path"]: row for row in index}
    if len(index) != len(pairs) or len(by_path) != len(index):
        fail(f"index has {len(index)} rows for {len(pairs)} pinned WDP files")
    sample_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"{sid}.bin" for sid in pairs):
        fail("sample directory does not match the pinned WDP list")
    members = data_dir / "downloads" / DATASET_ID / "members"
    hashes = set()
    total = 0
    for sid, pair in pairs.items():
        w, l = pair["wdp"], pair["las"]
        wdp = inflate(members / (w["member"].rsplit("/", 1)[1] + ".deflate"), int(w["compressed_size"]),
                      int(w["uncompressed_size"]), w["crc32"])
        las = inflate(members / (l["member"].rsplit("/", 1)[1] + ".deflate"), int(l["compressed_size"]),
                      int(l["uncompressed_size"]), l["crc32"])
        codes, n_packets = expected_codes(wdp, las, sid)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sid}.bin"
        row = by_path.get(rel)
        if row is None:
            fail(f"{sid}: missing index row")
        got = (data_dir / rel).read_bytes()
        if got != codes:
            fail(f"{sid}: emitted bytes differ from independent re-derivation")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                  "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(codes),
                  "value_count": len(codes), "waveform_packet_count": n_packets,
                  "sha256": hashlib.sha256(codes).hexdigest()}
        for key, value in expect.items():
            if row.get(key) != value:
                fail(f"{sid}: index {key}={row.get(key)!r}, expected {value!r}")
        if len(codes) < MIN_VALUES_PER_SAMPLE:
            fail(f"{sid}: only {len(codes)} values")
        hist = Counter(codes)
        share = hist.most_common(1)[0][1] / len(codes)
        if len(hist) < MIN_DISTINCT or share > MAX_MODE_SHARE:
            fail(f"{sid}: degenerate ({len(hist)} distinct values, mode share {share:.3f})")
        if row["sha256"] in hashes:
            fail(f"{sid}: duplicate sample content")
        hashes.add(row["sha256"])
        total += len(codes)
        print(f"ok {sid}: {len(codes)} values, {n_packets} packets, distinct {len(hist)}, mode share {share:.3f}",
              flush=True)
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare the primary series once")
    if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != total:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(index)}/{total}")
    print(f"verify ok: {len(index)} samples, {total} uint8 values")


if __name__ == "__main__":
    main()
