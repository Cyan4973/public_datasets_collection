#!/usr/bin/env python3
"""Independently re-derive and check the OpenMPIData frame samples.

* The data address of /measurement/data is located a second way, without the
  object-header walker: scan the HDF5 metadata prefix for the version-1
  object-header messages "dataspace (2000,1,3,53856)" and "layout v3
  contiguous, size 646,272,000" and require exactly one match each, then
  require agreement with the mdf_h5 parse.
* Every indexed sample is compared byte for byte with the source frame,
  re-hashed, and re-scanned (value count, min/max, non-constant channels,
  minimum number of distinct values, no duplicate frames).
* Manifest sample_count / total_size_bytes must equal the realized output.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import openmpi_meta as m  # noqa: E402

INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count")
MIN_DISTINCT = 1000


def scan_layout(prefix: bytes) -> int:
    """Find the contiguous layout + dataspace messages by message pattern."""
    layouts = []
    spaces = []
    dims = struct.pack("<4Q", m.FRAMES_TOTAL, 1, m.CHANNELS, m.SAMPLES)
    for pos in range(0, len(prefix) - 32):
        mtype, msize = struct.unpack_from("<HH", prefix, pos)
        if mtype == 0x0008 and msize >= 18 and prefix[pos + 8] == 3 and prefix[pos + 9] == 1:
            address, size = struct.unpack_from("<QQ", prefix, pos + 10)
            if size == m.DATA_SIZE:
                layouts.append(address)
        if mtype == 0x0001 and msize >= 40 and prefix[pos + 8] in (1, 2) and prefix[pos + 9] == 4:
            body_dims_at = pos + 8 + (8 if prefix[pos + 8] == 1 else 4)
            if prefix[body_dims_at : body_dims_at + 32] == dims:
                spaces.append(pos)
    if len(layouts) != 1 or len(spaces) != 1:
        raise SystemExit(f"pattern scan found layouts={layouts} dataspaces={spaces}; expected exactly one each")
    return layouts[0]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    root = args.data_root
    if sys.byteorder != "little":
        raise SystemExit("verify expects a little-endian host")
    manifest = tomllib.loads(open(args.manifest, encoding="utf-8").read())
    if manifest.get("dataset_id") != m.DATASET_ID:
        raise SystemExit("manifest dataset_id mismatch")
    primaries = [s for s in manifest.get("series", []) if s.get("role") == "primary"]
    if [s.get("id") for s in primaries] != [m.SERIES_ID]:
        raise SystemExit(f"expected exactly one primary series {m.SERIES_ID}")
    series = primaries[0]
    if (series.get("numeric_kind"), series.get("bit_width"), series.get("endianness")) != ("int", 16, "little"):
        raise SystemExit("manifest series type mismatch")

    downloads = os.path.join(root, "downloads", m.DATASET_ID)
    addresses: dict[str, int] = {}
    for phantom, facts in m.SOURCES.items():
        head = os.path.join(downloads, m.head_name(phantom))
        tail = os.path.join(downloads, m.tail_name(phantom))
        if os.path.getsize(head) != m.HEAD_BYTES or os.path.getsize(tail) != m.TAIL_BYTES:
            raise SystemExit(f"{phantom}: local range sizes changed")
        with open(head, "rb") as handle:
            prefix = handle.read(m.META_HEAD_BYTES)
        if hashlib.sha256(prefix).hexdigest() != facts["meta_head_sha256"]:
            raise SystemExit(f"{phantom}: metadata prefix SHA-256 mismatch")
        with open(tail, "rb") as handle:
            if hashlib.sha256(handle.read()).hexdigest() != facts["tail_sha256"]:
                raise SystemExit(f"{phantom}: tail SHA-256 mismatch")
        digest = hashlib.sha256()
        with open(head, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 22), b""):
                digest.update(chunk)
        if not facts["head_sha256"] or digest.hexdigest() != facts["head_sha256"]:
            raise SystemExit(f"{phantom}: head range SHA-256 unpinned or mismatched")
        scanned = scan_layout(prefix)
        sparse, reader = m.open_reader(head, tail)
        try:
            info = m.check_metadata(reader, phantom)
        finally:
            sparse.close()
        if scanned != info["data_address"]:
            raise SystemExit(f"{phantom}: pattern-scan address {scanned} != parsed address {info['data_address']}")
        if scanned + m.FRAMES_PER_FILE * m.FRAME_BYTES != m.HEAD_BYTES:
            raise SystemExit(f"{phantom}: kept frames do not end exactly at the downloaded range end")
        addresses[phantom] = scanned
        print(f"{phantom}: data_address={scanned} (pattern scan == object-header parse) background_frames={info['background_frame_count']} first_bg={info['background_first']}")

    index_path = os.path.join(root, "index", m.DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(index_path, encoding="utf-8") if line.strip()]
    expected = [(p, f) for p in m.SOURCES for f in range(m.FRAMES_PER_FILE)]
    got = [(r.get("phantom"), r.get("frame_index")) for r in rows]
    if got != expected:
        raise SystemExit("index rows do not cover exactly the leading frames of each phantom in order")
    hashes: set[str] = set()
    total = 0
    handles = {p: open(os.path.join(downloads, m.head_name(p)), "rb") for p in m.SOURCES}
    try:
        for row in rows:
            missing = [k for k in INDEX_KEYS if k not in row]
            if missing:
                raise SystemExit(f"index row missing {missing}")
            if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                    row["element_size_bytes"], row["value_count"], row["sample_size_bytes"]) != (
                    m.DATASET_ID, m.SERIES_ID, "int", 16, "little", 2, m.FRAME_VALUES, m.FRAME_BYTES):
                raise SystemExit(f"index row fields mismatch: {row['sample_path']}")
            if row.get("is_background_frame") != 0:
                raise SystemExit("background frame in output")
            path = os.path.join(root, row["sample_path"])
            data = open(path, "rb").read()
            if len(data) != m.FRAME_BYTES:
                raise SystemExit(f"{path}: size {len(data)}")
            offset = addresses[row["phantom"]] + row["frame_index"] * m.FRAME_BYTES
            if row.get("source_byte_offset") != offset:
                raise SystemExit(f"{path}: source offset mismatch")
            src = handles[row["phantom"]]
            src.seek(offset)
            if src.read(m.FRAME_BYTES) != data:
                raise SystemExit(f"{path}: bytes differ from the source frame")
            digest = hashlib.sha256(data).hexdigest()
            if digest != row.get("sha256"):
                raise SystemExit(f"{path}: sha256 mismatch")
            if digest in hashes:
                raise SystemExit(f"{path}: duplicate frame")
            hashes.add(digest)
            values = array("h")
            values.frombytes(data)
            if (min(values), max(values)) != (row.get("min"), row.get("max")):
                raise SystemExit(f"{path}: min/max mismatch")
            for ch in range(m.CHANNELS):
                part = values[ch * m.SAMPLES : (ch + 1) * m.SAMPLES]
                if min(part) == max(part):
                    raise SystemExit(f"{path}: channel {ch} constant")
            distinct = len(set(values))
            if distinct < MIN_DISTINCT:
                raise SystemExit(f"{path}: only {distinct} distinct values")
            top = collections.Counter(values).most_common(1)[0][1]
            if top > 0.05 * len(values):
                raise SystemExit(f"{path}: one value covers {top} of {len(values)} values")
            total += len(data)
    finally:
        for handle in handles.values():
            handle.close()

    series_dir = os.path.join(root, "samples", m.DATASET_ID, m.SERIES_ID)
    on_disk = sorted(os.listdir(series_dir))
    indexed = sorted(os.path.basename(r["sample_path"]) for r in rows)
    if on_disk != indexed:
        raise SystemExit("sample directory contains files not in the index (or vice versa)")
    if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series.get('sample_count')}/{series.get('total_size_bytes')} != realized {len(rows)}/{total}")
    print(f"verify=ok samples={len(rows)} bytes={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
