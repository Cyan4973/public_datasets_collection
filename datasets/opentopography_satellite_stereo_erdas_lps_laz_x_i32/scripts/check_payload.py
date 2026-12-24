#!/usr/bin/env python3
"""Validate one file's downloaded prefix + chunk-table tail against sources.tsv.

The DataSpace bucket's MinIO ETags are placeholders, so there is no server
digest. Checks instead (exit non-zero on any failure):
  * prefix length == pinned prefix_bytes; SHA-256 of bytes
    [0, offset_to_point_data + 8) (header, VLRs, chunk table pointer) == pinned
    header_sha256;
  * tail length and SHA-256 == pinned tail_bytes / tail_sha256 (the tail is
    the LASzip chunk table alone);
  * parsed header passes lazprefix.check_layout (generating_software
    'ERDAS IMAGINE*', X/Y scale 0.001, PDRF 0/2 with 20/26-byte records,
    LAS 1.2/1.3, LASzip compressor 2 with fixed 50,000-point chunks,
    POINT10 v2 [+ RGB12 v2]); pinned LAS version, point count, X offset,
    X min/max; chunk table pointer == pinned table_offset;
  * the chunk table decodes to ceil(point_count/50000) entries whose sum spans
    exactly offset_to_point_data+8 .. table_offset, and whose first 40 sizes
    equal the pinned chunk_bytes (so the prefix ends on a chunk boundary).
Prints the SHA-256 of the whole prefix (recorded in download_plan.tsv).
Usage: check_payload.py SOURCES.tsv FILE PREFIX_FILE TAIL_FILE LAZ_DIR
"""
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lazprefix  # noqa: E402


def main():
    sources, name, prefix_path, tail_path, laz_dir = sys.argv[1:6]
    sys.path.insert(0, laz_dir)
    import laszip
    lines = open(sources, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    rows = [dict(zip(cols, l.split("\t"))) for l in lines[1:]]
    row = [r for r in rows if r["file"] == name]
    if len(row) != 1:
        raise SystemExit(f"{name}: not exactly one row in sources.tsv")
    row = row[0]
    if row["compressed"] != "1":
        raise SystemExit(f"{name}: only LASzip-compressed files are pinned")
    prefix = open(prefix_path, "rb").read()
    tail = open(tail_path, "rb").read()
    otp = int(row["offset_to_point_data"])
    if len(prefix) != int(row["prefix_bytes"]):
        raise SystemExit(f"prefix length {len(prefix)} != {row['prefix_bytes']}")
    if hashlib.sha256(prefix[: otp + 8]).hexdigest() != row["header_sha256"]:
        raise SystemExit("header block SHA-256 differs from pinned")
    if len(tail) != int(row["tail_bytes"]) or hashlib.sha256(tail).hexdigest() != row["tail_sha256"]:
        raise SystemExit("chunk table tail length/SHA-256 differs from pinned")
    hdr = lazprefix.parse_header(prefix, laszip)
    reason = lazprefix.check_layout(hdr)
    if reason:
        raise SystemExit(f"layout: {reason}")
    if (hdr["version"], hdr["point_format"], hdr["point_record_length"]) != \
            (row["las_version"], int(row["point_format"]), int(row["record_length"])):
        raise SystemExit("LAS version / point format / record length not as pinned")
    if hdr["offset_to_point_data"] != otp or hdr["point_count"] != int(row["point_count"]):
        raise SystemExit("offset_to_point_data / point count not as pinned")
    if (repr(hdr["offset"][0]), repr(hdr["min"][0]), repr(hdr["max"][0])) != \
            (row["x_offset"], row["x_min"], row["x_max"]):
        raise SystemExit("X offset / bounds not as pinned")
    if hdr["table_pointer"] != int(row["table_offset"]):
        raise SystemExit("chunk table pointer not as pinned")
    sizes, used = lazprefix.decode_chunk_table(tail, laszip)
    if used != len(tail) or len(sizes) != -(-hdr["point_count"] // lazprefix.CHUNK_POINTS):
        raise SystemExit("chunk table does not match the header point count")
    if otp + 8 + sum(sizes) != int(row["table_offset"]):
        raise SystemExit("chunk sizes do not span the point region")
    if ",".join(map(str, sizes[: lazprefix.N_CHUNKS])) != row["chunk_bytes"]:
        raise SystemExit("first chunk sizes not as pinned")
    print(hashlib.sha256(prefix).hexdigest())


if __name__ == "__main__":
    main()
