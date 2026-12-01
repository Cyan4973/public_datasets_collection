#!/usr/bin/env python3
"""Validate an extracted .flo5 member against its pinned sources.tsv row.

  member.py write <member.flo5> <sidecar.json> <sources.tsv> <scene_id> <zip_size> <cd_sha256>
      full check (size, CRC-32, HDF5 decode to float16[2160, 3840, 2]),
      then write the JSON sidecar (identity + sha256)
  member.py check <member.flo5> <sidecar.json> <sources.tsv> <scene_id>
      re-check a previously downloaded member (exit 1 if anything differs)
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spring_h5  # noqa: E402

SHAPE = (2160, 3840, 2)
CHUNK = (135, 240, 1, 2)


def pinned_row(sources: Path, scene: str) -> dict:
    with open(sources, newline="", encoding="utf-8") as handle:
        rows = [r for r in csv.DictReader(handle, delimiter="\t") if r["scene_id"] == scene]
    if len(rows) != 1:
        raise SystemExit(f"FATAL: scene {scene} appears {len(rows)} times in {sources}")
    return rows[0]


def check_payload(data: bytes, row: dict) -> list[str]:
    errors = []
    if len(data) != int(row["uncompressed_size"]):
        errors.append(f"size {len(data)} != pinned {row['uncompressed_size']}")
    crc = f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"
    if crc != row["crc32"]:
        errors.append(f"CRC-32 {crc} != pinned {row['crc32']}")
    if errors:
        return errors
    try:
        dec = spring_h5.decode_file(data, "flow")
    except spring_h5.H5Error as exc:
        return [f"HDF5 decode failed: {exc}"]
    ds = dec.dataset
    if dec.root_links != ["flow"] or ds.shape != SHAPE or ds.typecode != "e" or ds.chunk_shape != CHUNK:
        errors.append(f"unexpected HDF5 content links={dec.root_links} shape={ds.shape} "
                      f"type={ds.typecode} chunk={ds.chunk_shape}")
    if [f[0] for f in ds.filters] != [1] or dec.chunk_count != 512:
        errors.append(f"unexpected filters {ds.filters} or chunk count {dec.chunk_count}")
    return errors


def main(argv: list[str]) -> int:
    if len(argv) >= 6 and argv[1] in ("write", "check"):
        member, sidecar, sources, scene = Path(argv[2]), Path(argv[3]), Path(argv[4]), argv[5]
    else:
        print(__doc__, file=sys.stderr)
        return 2
    row = pinned_row(sources, scene)
    data = member.read_bytes()
    if argv[1] == "check":
        try:
            meta = json.loads(sidecar.read_text())
        except (OSError, ValueError):
            return 1
        if meta.get("member_name") != row["member_name"] or meta.get("member_sha256") != hashlib.sha256(data).hexdigest():
            return 1
        return 1 if check_payload(data, row) else 0
    if len(argv) != 8:
        print(__doc__, file=sys.stderr)
        return 2
    errors = check_payload(data, row)
    if errors:
        print(f"FATAL: {member}: {'; '.join(errors)}", file=sys.stderr)
        return 1
    meta = {
        "scene_id": scene,
        "frame_id": row["frame_id"],
        "member_name": row["member_name"],
        "local_header_offset": int(row["local_header_offset"]),
        "compressed_size": int(row["compressed_size"]),
        "member_size_bytes": len(data),
        "member_crc32": row["crc32"],
        "member_sha256": hashlib.sha256(data).hexdigest(),
        "zip_size_bytes": int(argv[6]),
        "central_directory_sha256": argv[7],
    }
    sidecar.write_text(json.dumps(meta, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
