#!/usr/bin/env python3
"""Validate one tile's downloaded prefix + chunk-table tail against sources.tsv.

The pc-bulk bucket's MinIO ETags are all-zero placeholders, so there is no
server digest. Checks instead (exit non-zero on any failure):
  * prefix length == pinned prefix_bytes; SHA-256 of bytes
    [0, offset_to_point_data + 8) (header, VLRs, chunk table pointer) == pinned
    header_sha256;
  * tail length and SHA-256 == pinned tail_bytes / tail_sha256;
  * parsed header: lazprefix.check_layout (LAS 1.2, Agisoft Metashape,
    compressed PDRF 2, 29-byte records, scale 0.001, LASzip compressor 2 /
    50,000-point chunks / POINT10 v2 + RGB12 v2 + BYTE v2, exactly one
    extra-bytes descriptor of data_type 22 named 'normals'); pinned point
    count, descriptor scale, chunk table pointer == pinned table_offset;
  * the chunk table decodes to ceil(point_count/50000) entries whose sum spans
    exactly offset_to_point_data+8 .. table_offset, and whose first
    prefix_chunks sizes equal the pinned chunk_bytes (so the prefix ends on a
    chunk boundary).
Prints the SHA-256 of the whole prefix (recorded in download_plan.tsv).
Usage: check_payload.py SOURCES.tsv TILE PREFIX_FILE TAIL_FILE LAZ_DIR
"""
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lazprefix  # noqa: E402


def main():
    sources, tile, prefix_path, tail_path, laz_dir = sys.argv[1:6]
    sys.path.insert(0, laz_dir)
    import laszip
    lines = open(sources, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    rows = [dict(zip(cols, l.split("\t"))) for l in lines[1:]]
    row = [r for r in rows if r["tile"] == tile]
    if len(row) != 1:
        raise SystemExit(f"{tile}: not exactly one row in sources.tsv")
    row = row[0]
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
    if hdr["offset_to_point_data"] != otp or hdr["point_count"] != int(row["point_count"]):
        raise SystemExit("offset_to_point_data / point count not as pinned")
    eb = lazprefix.extra_bytes_descriptors(hdr)[0]
    if ",".join(repr(s) for s in eb["scale"]) != row["normal_scale"]:
        raise SystemExit("normals descriptor scale not as pinned")
    if hdr["table_pointer"] != int(row["table_offset"]):
        raise SystemExit("chunk table pointer not as pinned")
    sizes, used = lazprefix.decode_chunk_table(tail, laszip)
    if used != len(tail) or len(sizes) != -(-hdr["point_count"] // lazprefix.CHUNK_POINTS):
        raise SystemExit("chunk table does not match the header point count")
    if otp + 8 + sum(sizes) != int(row["table_offset"]):
        raise SystemExit("chunk sizes do not span the point region")
    take = int(row["prefix_chunks"])
    if take != min(lazprefix.N_CHUNKS, len(sizes)):
        raise SystemExit("prefix_chunks not min(10, n_chunks)")
    if ",".join(map(str, sizes[:take])) != row["chunk_bytes"]:
        raise SystemExit("first chunk sizes not as pinned")
    print(hashlib.sha256(prefix).hexdigest())


if __name__ == "__main__":
    main()
