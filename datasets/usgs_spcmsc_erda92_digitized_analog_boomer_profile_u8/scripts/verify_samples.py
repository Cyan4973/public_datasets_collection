#!/usr/bin/env python3
"""Independent verification for usgs_spcmsc_erda92_digitized_analog_boomer_profile_u8.

Does not import the build helper. For every pinned SEG-Y line it re-inflates
the downloaded ZIP member range in one shot (zlib.decompress), checks the CRC32
and SEG-Y layout, then proves the stored uint8 sample is exact by the inverse
mapping: widening each stored byte p back to the big-endian int16 p*128 must
reproduce the source trace sample bytes bit for bit (so every source value was
a non-negative multiple of 128 in 0..32640 and nothing was dropped or
reordered). A few traces per line are also re-decoded with struct.unpack and
compared value by value. Then it recomputes the index statistics, the sha256,
the regime guard (mode 0, zero share >= 0.40, >= 64 distinct levels), rejects
constant or duplicate samples, and checks manifest sample_count and
total_size_bytes.
"""
from __future__ import annotations

import binascii
import collections
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "usgs_spcmsc_erda92_digitized_analog_boomer_profile_u8"
SERIES_ID = "boomer_scan_grey_u8"
WIDEN_HI = bytes((p >> 1) for p in range(256))
WIDEN_LO = bytes(((p & 1) << 7) for p in range(256))


def die(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    recipe = Path(sys.argv[1])
    data_root = Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        die("manifest must declare exactly one primary series boomer_scan_grey_u8")
    series = series[0]
    lines = (recipe / "sources.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    records = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(records) != len(rows):
        die(f"index has {len(records)} records, sources.tsv {len(rows)}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(Path(r["member"]).stem + ".bin" for r in rows):
        die(f"sample directory content differs from sources.tsv: {on_disk}")
    seen_hashes = set()
    total = 0
    for row, rec in zip(rows, records):
        member = row["member"]
        ns, ntr, usize = int(row["ns"]), int(row["traces"]), int(row["uncompressed_size"])
        expect_path = f"samples/{DATASET_ID}/{SERIES_ID}/{Path(member).stem}.bin"
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": expect_path,
                 "numeric_kind": "uint", "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                 "source_member": member}
        for key, value in fixed.items():
            if rec.get(key) != value:
                die(f"{member}: index field {key}={rec.get(key)!r}, expected {value!r}")
        if rec.get("float_format") is not None:
            die(f"{member}: unexpected float_format")
        # --- source re-derivation
        raw = (data_root / "downloads" / DATASET_ID / "members" / f"{member}.zip-range").read_bytes()
        if raw[:4] != b"PK\x03\x04":
            die(f"{member}: bad local header")
        nlen, elen = struct.unpack("<HH", raw[26:30])
        start = 30 + nlen + elen
        comp = raw[start:]
        if len(comp) != int(row["compressed_size"]):
            die(f"{member}: compressed payload {len(comp)} != {row['compressed_size']}")
        seg = zlib.decompress(comp, -15)
        if len(seg) != usize or binascii.crc32(seg) != int(row["crc32"]):
            die(f"{member}: inflated size/CRC mismatch")
        fmt = struct.unpack(">H", seg[3224:3226])[0]
        file_ns = struct.unpack(">H", seg[3220:3222])[0]
        ext = struct.unpack(">h", seg[3504:3506])[0]
        if fmt != 3 or file_ns != ns or ext != 0:
            die(f"{member}: format {fmt} ns {file_ns} ext {ext}")
        tlen = 240 + 2 * ns
        if 3600 + ntr * tlen != len(seg):
            die(f"{member}: file size is not 3600 + n*(240+2*ns)")
        sample = (data_root / expect_path).read_bytes()
        if len(sample) != ntr * ns or rec.get("sample_size_bytes") != len(sample) \
                or rec.get("value_count") != len(sample) or rec.get("shape") != [ntr, ns]:
            die(f"{member}: sample size/shape mismatch")
        widened = bytearray(2 * ns)
        for t in range(ntr):
            px = sample[t * ns:(t + 1) * ns]
            widened[0::2] = px.translate(WIDEN_HI)
            widened[1::2] = px.translate(WIDEN_LO)
            src = seg[3600 + t * tlen + 240:3600 + (t + 1) * tlen]
            if widened != src:
                die(f"{member}: trace {t} does not round-trip (source value not pixel*128 or mismatch)")
        for t in sorted({0, ntr // 3, ntr // 2, ntr - 1}):
            vals = struct.unpack(f">{ns}h", seg[3600 + t * tlen + 240:3600 + (t + 1) * tlen])
            if bytes(v >> 7 for v in vals) != sample[t * ns:(t + 1) * ns] or any(v % 128 for v in vals):
                die(f"{member}: struct spot-check failed at trace {t}")
        del seg, raw, comp
        # --- statistics
        hist = collections.Counter(sample)
        n = len(sample)
        digest = hashlib.sha256(sample).hexdigest()
        stats = {"min": min(hist), "max": max(hist), "distinct_values": len(hist),
                 "zero_share": round(hist[0] / n, 6), "share_255": round(hist[255] / n, 6), "sha256": digest}
        for key, value in stats.items():
            if rec.get(key) != value:
                die(f"{member}: index {key}={rec.get(key)!r}, recomputed {value!r}")
        if len(hist) < 64 or hist.most_common(1)[0][0] != 0 or hist[0] / n < 0.40:
            die(f"{member}: degenerate or wrong regime (distinct {len(hist)}, zero {hist[0] / n:.3f})")
        if digest in seen_hashes:
            die(f"{member}: duplicate sample content")
        seen_hashes.add(digest)
        total += n
        print(f"ok {member} traces={ntr} ns={ns} bytes={n} zero={hist[0] / n:.3f} distinct={len(hist)}", flush=True)
    if series["sample_count"] != len(records) or series["total_size_bytes"] != total:
        die(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
            f"!= realized {len(records)}/{total}")
    if total > 1_000_000_000:
        die("primary output exceeds 1 GB")
    print(f"verify ok samples={len(records)} total_bytes={total}")


if __name__ == "__main__":
    main()
