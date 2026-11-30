#!/usr/bin/env python3
"""Independently re-derive and check every ZDR sample.

Written separately from build_zdr.py: walks the bzip2 streams by
end-of-stream chaining (cross-checked against the LDM control words), unpacks
gates with struct instead of array.byteswap, and compares byte-for-byte with
the emitted samples. Also checks the index, manifest counts, the code domain,
and rejects constant or degenerate samples (same policy as the build).
"""
from __future__ import annotations

import argparse
import bz2
import collections
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "unidata_nexrad_level2_khgx_beryl_zdr_u16"
SERIES_ID = "khgx_l2_zdr_codes_u16"


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def messages(data: bytes):
    """Yield (type, payload_bytes_from_message_header) for every message."""
    pos = 24
    while pos < len(data):
        (ctl,) = struct.unpack_from(">i", data, pos)
        start = pos + 4
        dec = bz2.BZ2Decompressor()
        out = bytearray()
        step = 1 << 20
        cursor = start
        while not dec.eof:
            if cursor >= len(data):
                fail("bzip2 stream runs past end of file")
            chunk = data[cursor : cursor + step]
            out += dec.decompress(chunk)
            cursor += len(chunk)
        consumed = cursor - len(dec.unused_data) - start
        if consumed != abs(ctl):
            fail(f"LDM control word {abs(ctl)} != bzip2 stream length {consumed}")
        pos = start + consumed
        rec = bytes(out)
        off = 0
        while off + 28 <= len(rec):
            mtype = rec[off + 15]
            if mtype == 31:
                (hw,) = struct.unpack_from(">H", rec, off + 12)
                length = 12 + 2 * hw
            else:
                length = 2432
            yield mtype, rec[off + 12 : off + length]
            off += length
        if off != len(rec):
            fail(f"LDM record leaves {len(rec) - off} trailing bytes")


def rederive(path: Path) -> tuple[bytes, int]:
    data = path.read_bytes()
    if data[:9] != b"AR2V0006." or data[20:24] != b"KHGX":
        fail(f"{path.name}: bad header")
    out = bytearray()
    vcp = None
    radials = 0
    for mtype, msg in messages(data):
        if mtype == 5:
            vcp = struct.unpack_from(">H", msg, 16 + 4)[0]
            continue
        if mtype != 31:
            continue
        body = msg[16:]
        count = struct.unpack_from(">H", body, 30)[0]
        for i in range(count):
            (ptr,) = struct.unpack_from(">I", body, 32 + 4 * i)
            if body[ptr : ptr + 4] != b"DZDR":
                continue
            n = struct.unpack_from(">H", body, ptr + 8)[0]
            if body[ptr + 19] != 16:
                fail(f"{path.name}: ZDR word size {body[ptr + 19]}")
            if struct.unpack_from(">ff", body, ptr + 20) != (32.0, 418.0):
                fail(f"{path.name}: ZDR scale/offset changed")
            vals = struct.unpack_from(f">{n}H", body, ptr + 28)
            out += struct.pack(f"<{n}H", *vals)
            radials += 1
    if vcp != 212:
        fail(f"{path.name}: VCP {vcp}")
    return bytes(out), radials


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()
    root = args.data_root
    manifest = tomllib.loads((args.recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = {s["id"]: s for s in manifest["series"]}[SERIES_ID]
    pins = [l.split("\t") for l in (args.recipe / "volumes.tsv").read_text().splitlines() if l and not l.startswith("#")]
    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != len(pins):
        fail(f"index has {len(rows)} rows for {len(pins)} pinned volumes")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = sorted(Path(r["sample_path"]).name for r in rows)
    if on_disk != expected_names:
        fail("sample directory does not match index")

    total_bytes = total_values = zeros = ones = 0
    for (key, size, _etag), row in zip(pins, rows):
        name = key.rsplit("/", 1)[-1]
        if row["source_key"] != key:
            fail(f"index order/key mismatch {row['source_key']} != {key}")
        for field, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                            ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row[field] != want:
                fail(f"{name}: index {field}={row[field]!r}")
        src = root / "downloads" / DATASET_ID / name
        if src.stat().st_size != int(size):
            fail(f"{name}: download size changed")
        derived, zdr_radials = rederive(src)
        sample = (root / row["sample_path"]).read_bytes()
        if sample != derived:
            fail(f"{name}: sample bytes differ from independent re-derivation")
        if hashlib.sha256(sample).hexdigest() != row["sha256"]:
            fail(f"{name}: sha256 mismatch")
        n = len(sample) // 2
        if len(sample) != row["sample_size_bytes"] or n != row["value_count"] or zdr_radials != row["zdr_radials"]:
            fail(f"{name}: size/count mismatch")
        if sys.byteorder != "little":
            fail("verifier counts codes via a native uint16 view; run on a little-endian host")
        counts = collections.Counter(memoryview(sample).cast("H"))
        valid_codes = [c for c in counts if c >= 2]
        z, o = counts.get(0, 0), counts.get(1, 0)
        if (z, o) != (row["below_threshold_count"], row["range_folded_count"]):
            fail(f"{name}: code 0/1 counts differ from index")
        if len(counts) < 200 or (n - z - o) / n < 0.20:
            fail(f"{name}: degenerate sample (distinct={len(counts)}, valid={(n - z - o) / n:.3f})")
        if max(counts) > 65535 or min(valid_codes) != row["min_valid_code"] or max(counts) != row["max_code"]:
            fail(f"{name}: code range mismatch")
        total_bytes += len(sample)
        total_values += n
        zeros += z
        ones += o
        print(f"ok {name} values={n} valid={(n - z - o) / n:.3f} codes={min(valid_codes)}..{max(counts)}")

    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest counts {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(f"verify ok samples={len(rows)} bytes={total_bytes} values={total_values} "
          f"code0_share={zeros / total_values:.4f} code1_share={ones / total_values:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
