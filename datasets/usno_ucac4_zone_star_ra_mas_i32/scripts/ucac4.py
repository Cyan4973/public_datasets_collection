#!/usr/bin/env python3
"""UCAC4 zone-file RA extraction (pure standard library).

Subcommands:
  validate  semantic check of one downloaded zone file (used by download.sh)
  build     emit one little-endian int32 RA sample per zone file + index

UCAC4 zone files z001..z900 are flat arrays of 78-byte little-endian records
("PC-style sequence of bytes", ucac4doc.txt section 5).  Record bytes 1-4 are
`ra` (I*4, mas, J2000 ICRS), bytes 5-8 are `spd` (I*4, mas, south pole
distance).  Zone z covers spd in [(z-1)*720000, z*720000) mas (0.2 degree).
Records are sorted by RA inside a zone.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import struct
import sys
from pathlib import Path

DATASET_ID = "usno_ucac4_zone_star_ra_mas_i32"
SERIES_ID = "ucac4_zone_star_ra_mas_i32"
RECORD_BYTES = 78
RA_LIMIT = 1_296_000_000  # 360 deg in mas
ZONE_MAS = 720_000  # 0.2 deg in mas
REC = struct.Struct("<ii70x")
assert REC.size == RECORD_BYTES


def read_sources(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header != ["zone", "file", "size_bytes", "star_count", "md5"]:
        raise SystemExit(f"unexpected sources.tsv header: {header}")
    for line in lines[1:]:
        if not line.strip():
            continue
        zone, name, size, count, md5 = line.split("\t")
        rows.append(
            {"zone": int(zone), "file": name, "size_bytes": int(size),
             "star_count": int(count), "md5": md5}
        )
    return rows


def decode_zone(buf: bytes, zone: int, name: str) -> list[int]:
    """Decode RA, enforcing the record-structure invariants. Returns RA list."""
    if len(buf) == 0 or len(buf) % RECORD_BYTES:
        raise SystemExit(f"{name}: size {len(buf)} is not a positive multiple of {RECORD_BYTES}")
    lo, hi = (zone - 1) * ZONE_MAS, zone * ZONE_MAS
    ras: list[int] = []
    prev = -1
    for k, (ra, spd) in enumerate(REC.iter_unpack(buf)):
        if not 0 <= ra < RA_LIMIT:
            raise SystemExit(f"{name}: record {k} RA {ra} outside [0, {RA_LIMIT})")
        if ra < prev:
            raise SystemExit(f"{name}: record {k} RA {ra} < previous {prev} (not RA-sorted)")
        if not lo <= spd < hi:
            raise SystemExit(f"{name}: record {k} SPD {spd} outside zone band [{lo}, {hi})")
        ras.append(ra)
        prev = ra
    if len(set(ras)) < 2:
        raise SystemExit(f"{name}: degenerate RA column")
    return ras


def cmd_validate(args: argparse.Namespace) -> None:
    buf = Path(args.file).read_bytes()
    ras = decode_zone(buf, args.zone, Path(args.file).name)
    if args.expect_count is not None and len(ras) != args.expect_count:
        raise SystemExit(f"{args.file}: {len(ras)} records, expected {args.expect_count}")
    print(f"zone_validation=ok zone={args.zone} records={len(ras)} ra_min={ras[0]} ra_max={ras[-1]}")


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root).resolve()
    downloads = Path(args.downloads)
    out_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    sources = read_sources(Path(args.sources))
    expected_names = {f"{row['file']}.bin" for row in sources}
    for stale in out_dir.glob("*.bin"):
        if stale.name not in expected_names:
            stale.unlink()
    rows = []
    total_values = 0
    total_bytes = 0
    for row in sources:
        src = downloads / row["file"]
        buf = src.read_bytes()
        if len(buf) != row["size_bytes"]:
            raise SystemExit(f"{src}: size {len(buf)} != pinned {row['size_bytes']}")
        md5 = hashlib.md5(buf).hexdigest()
        if md5 != row["md5"]:
            raise SystemExit(f"{src}: md5 {md5} != pinned {row['md5']}")
        ras = decode_zone(buf, row["zone"], row["file"])
        if len(ras) != row["star_count"]:
            raise SystemExit(f"{src}: {len(ras)} records != pinned {row['star_count']}")
        arr = array.array("i", ras)
        if arr.itemsize != 4:
            raise SystemExit("platform int is not 32-bit")
        if sys.byteorder != "little":
            arr.byteswap()
        payload = arr.tobytes()
        out = out_dir / f"{row['file']}.bin"
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(payload)
        tmp.replace(out)
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.resolve().relative_to(data_root)),
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(ras),
                "zone": row["zone"],
                "spd_band_mas": [(row["zone"] - 1) * ZONE_MAS, row["zone"] * ZONE_MAS],
                "source_file": f"u4b/{row['file']}",
                "source_md5": row["md5"],
                "min": ras[0],
                "max": ras[-1],
                "distinct_values": len(set(ras)),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
        total_values += len(ras)
        total_bytes += len(payload)
        print(f"zone={row['zone']:03d} values={len(ras)} bytes={len(payload)} ra=[{ras[0]},{ras[-1]}]")
    tmp_index = index_path.with_suffix(".jsonl.part")
    with tmp_index.open("w", encoding="utf-8") as handle:
        for item in rows:
            handle.write(json.dumps(item, sort_keys=True) + "\n")
    tmp_index.replace(index_path)
    print(f"build_summary samples={len(rows)} values={total_values} bytes={total_bytes}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("file")
    v.add_argument("--zone", type=int, required=True)
    v.add_argument("--expect-count", type=int)
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True)
    b.add_argument("--downloads", required=True)
    b.add_argument("--samples-dir", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--data-root", required=True)
    args = parser.parse_args()
    {"validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
