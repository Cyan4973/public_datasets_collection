#!/usr/bin/env python3
"""Verify: independently re-derive the fid selection and every sample.

This reader does not use zipfile: it walks each zip's central directory with
struct, follows local headers, inflates members with raw zlib and checks
CRC-32. It re-parses acqus with its own key lookup, re-selects conforming
fids, drops later byte-identical copies (same policy as build), and
byte-compares each re-decoded transient with the emitted sample.
It also checks the index rows, manifest totals, and rejects constant,
duplicate, or structurally degenerate samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "pride_pxd058240_autoflex_maldi_tof_fid_counts_i32"
SERIES_ID = "autoflex_maldi_tof_fid_counts_i32"
TD = 177152
PINS = {
    "BYTORDA": "0",
    "TD": "177152",
    "DW": "0.2",
    "NoSHOTS": "10000",
    "INSTRUM": "<C71AUTOFLEX>",
    "InstrID": "<8264320.00736>",
    "DIGTYP": "16",
    "DELAY": "32932",
}


def central_directory(path: Path) -> dict[str, tuple[int, int, int, int, int]]:
    data = path.read_bytes()
    eocd = data.rfind(b"PK\x05\x06", max(0, len(data) - 66000))
    if eocd < 0:
        raise SystemExit(f"{path.name}: no EOCD")
    entries, cd_size, cd_off = struct.unpack_from("<HII", data, eocd + 10)
    members = {}
    p = cd_off
    for _ in range(entries):
        if data[p : p + 4] != b"PK\x01\x02":
            raise SystemExit(f"{path.name}: bad central directory entry at {p}")
        method, crc, csize, usize = struct.unpack_from("<H4xIII", data, p + 10)
        nlen, elen, clen = struct.unpack_from("<HHH", data, p + 28)
        (lho,) = struct.unpack_from("<I", data, p + 42)
        name = data[p + 46 : p + 46 + nlen].decode("cp437")
        members[name] = (method, crc, csize, usize, lho)
        p += 46 + nlen + elen + clen
    if p != cd_off + cd_size:
        raise SystemExit(f"{path.name}: central directory size mismatch")
    return members


def read_member(data: bytes, entry: tuple[int, int, int, int, int]) -> bytes:
    method, crc, csize, usize, lho = entry
    if data[lho : lho + 4] != b"PK\x03\x04":
        raise SystemExit("bad local header")
    nlen, elen = struct.unpack_from("<HH", data, lho + 26)
    start = lho + 30 + nlen + elen
    blob = data[start : start + csize]
    if method == 8:
        out = zlib.decompress(blob, -15)
    elif method == 0:
        out = blob
    else:
        raise SystemExit(f"unsupported compression method {method}")
    if len(out) != usize or (zlib.crc32(out) & 0xFFFFFFFF) != crc:
        raise SystemExit("member CRC/size mismatch")
    return out


def acqus_value(text: str, key: str) -> str | None:
    prefix = f"##${key}="
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    return None


def is_fid(name: str) -> bool:
    parts = name.split("/")
    return len(parts) == 5 and parts[2:] == ["1", "1Ref", "fid"] and all(parts[:2])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pins", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root).resolve()
    downloads = data_root / "downloads" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_member = {}
    for row in rows:
        key = (row["source_zip"], row["source_member"])
        if key in by_member:
            raise SystemExit(f"duplicate index row for {key}")
        by_member[key] = row
        for k, v in {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "value_count": TD,
            "sample_size_bytes": 4 * TD,
        }.items():
            if row.get(k) != v:
                raise SystemExit(f"index row {key}: {k}={row.get(k)!r} != {v!r}")

    zip_names = [
        line.split("\t")[0]
        for line in Path(args.pins).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    expected = set()
    hashes: dict[str, tuple[str, str]] = {}
    duplicates = set()
    total_values = 0
    total_bytes = 0
    for zip_name in zip_names:
        zpath = downloads / zip_name
        data = zpath.read_bytes()
        members = central_directory(zpath)
        for name in sorted(n for n in members if is_fid(n)):
            acq_name = name[:-3] + "acqus"
            if acq_name not in members:
                continue
            text = read_member(data, members[acq_name]).decode("latin-1")
            if any(acqus_value(text, k) != v for k, v in PINS.items()):
                continue
            key = (zip_name, name)
            raw = read_member(data, members[name])
            if len(raw) != 4 * TD:
                raise SystemExit(f"{key}: fid length {len(raw)}")
            digest = hashlib.sha256(raw).hexdigest()
            if digest in hashes:
                # Same policy as build: a later byte-identical copy is dropped.
                if key in by_member:
                    raise SystemExit(f"{key}: exact duplicate of {hashes[digest]} was emitted")
                duplicates.add((key, hashes[digest]))
                continue
            hashes[digest] = key
            expected.add(key)
            row = by_member.get(key)
            if row is None:
                raise SystemExit(f"conforming fid missing from index: {key}")
            sample_path = data_root / row["sample_path"]
            if sample_path.parent != sample_dir:
                raise SystemExit(f"{key}: sample outside series dir")
            stored = sample_path.read_bytes()
            if stored != raw:
                raise SystemExit(f"{key}: emitted sample differs from source transient")
            values = struct.unpack(f"<{TD}i", stored)
            vmin, vmax = min(values), max(values)
            if vmin == vmax:
                raise SystemExit(f"{key}: constant sample")
            distinct = len(set(values))
            if distinct < 100:
                raise SystemExit(f"{key}: degenerate sample with {distinct} distinct values")
            if (row["min"], row["max"]) != (vmin, vmax):
                raise SystemExit(f"{key}: index min/max {row['min']},{row['max']} != {vmin},{vmax}")
            if row["values_above_32767"] != sum(1 for v in values if v > 32767):
                raise SystemExit(f"{key}: values_above_32767 mismatch")
            if row["negative_values"] != sum(1 for v in values if v < 0):
                raise SystemExit(f"{key}: negative_values mismatch")
            if hashlib.sha256(stored).hexdigest() != row["sha256"]:
                raise SystemExit(f"{key}: sha256 mismatch")
            total_values += len(values)
            total_bytes += len(stored)
        print(f"verified zip={zip_name} conforming={sum(1 for z, _ in expected if z == zip_name)}", flush=True)

    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    built_dups = {
        ((d["zip"], d["member"]), tuple(d["duplicate_of"].split(":", 1)))
        for d in stats["dropped"]
        if d["reason"].startswith("exact byte duplicate")
    }
    if built_dups != duplicates:
        raise SystemExit(f"duplicate drops differ: build {sorted(built_dups)} vs verify {sorted(duplicates)}")
    if len(duplicates) > 0.02 * (len(expected) + len(duplicates)):
        raise SystemExit(f"too many exact duplicates ({len(duplicates)}); inspect the source")
    for dup, orig in sorted(duplicates):
        print(f"exact_duplicate_dropped {dup[0]}:{dup[1]} == {orig[0]}:{orig[1]}")
    extra = set(by_member) - expected
    if extra:
        raise SystemExit(f"index rows without a conforming source fid: {sorted(extra)[:5]}")
    on_disk = {p.name for p in sample_dir.glob("*.bin")}
    indexed = {Path(r["sample_path"]).name for r in rows}
    if on_disk != indexed:
        raise SystemExit(f"sample files on disk != indexed ({len(on_disk)} vs {len(indexed)})")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest must declare exactly one series entry for the fid series")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']}"
            f" != realized {len(rows)}/{total_bytes}"
        )
    if len(rows) < 20:
        raise SystemExit(f"too few samples ({len(rows)})")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} distinct_sha256={len(hashes)} duplicates_dropped={len(duplicates)}")


if __name__ == "__main__":
    main()
