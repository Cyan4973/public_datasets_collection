#!/usr/bin/env python3
"""Resolve sources.tsv / excluded.tsv from the bucket listings, header and tail ranges.

Usage:
  resolve_sources.py list SALT.xml FERRUM.xml > tiles.tsv
      tiles.tsv: tile, key, size_bytes, last_modified (every .laz key)
  resolve_sources.py pin TILES.tsv HEAD_DIR TAIL_DIR SIZES.tsv LAZ_DIR OUT_DIR
      HEAD_DIR/<tile>.head = bytes 0..4095, TAIL_DIR/<tile>.tail = bytes
      table_offset..end, SIZES.tsv = tile<TAB>HEAD Content-Length.
      Writes OUT_DIR/sources.tsv and OUT_DIR/excluded.tsv.

Selection is header-based and content-blind: every .laz tile of CA21_Salt and
CA21_Ferrum whose HEAD size equals the listing size, whose layout passes
lazprefix.check_layout (LAS 1.2, Agisoft Metashape, compressed PDRF 2, 29-byte
records, scale 0.001, LASzip compressor 2 / 50,000-point chunks / POINT10 v2 +
RGB12 v2 + BYTE v2 (3), exactly one extra-bytes descriptor: data_type 22
char[3] 'normals') and that holds at least 1,000 points. The prefix is the
first min(10, n_chunks) chunks.
"""
import hashlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lazprefix  # noqa: E402

BASE = "https://opentopography.s3.sdsc.edu/pc-bulk/"
PREFIXES = ("CA21_Salt/", "CA21_Ferrum/")


def list_tiles(*listings):
    seen = set()
    for path, prefix in zip(listings, PREFIXES):
        x = open(path, encoding="utf-8").read()
        if "<IsTruncated>false</IsTruncated>" not in x:
            raise SystemExit(f"{path}: listing is truncated")
        items = re.findall(r"<Key>(.*?)</Key><LastModified>(.*?)</LastModified><ETag>.*?</ETag>"
                           r"<Size>(\d+)</Size>", x)
        n = 0
        for key, lm, size in sorted(items):
            if key.startswith(prefix) and key.endswith(".laz"):
                tile = key.rsplit("/", 1)[1]
                if tile in seen:
                    raise SystemExit(f"duplicate tile name {tile}")
                seen.add(tile)
                n += 1
                print(f"{tile}\t{key}\t{size}\t{lm}")
        print(f"# {prefix} laz keys={n}", file=sys.stderr)


def pin(tiles, hdir, tdir, sizes_tsv, laz_dir, out_dir):
    sys.path.insert(0, laz_dir)
    import laszip
    head_sizes = dict(l.rstrip("\n").split("\t") for l in open(sizes_tsv, encoding="utf-8") if l.strip())
    cols = ["tile", "campaign", "key", "size_bytes", "last_modified", "url", "point_count",
            "offset_to_point_data", "table_offset", "n_chunks", "prefix_chunks", "prefix_points",
            "prefix_bytes", "header_sha256", "tail_bytes", "tail_sha256", "normal_scale",
            "chunk_bytes"]
    keep, excl = [], []
    for line in open(tiles, encoding="utf-8"):
        tile, key, size, lm = line.rstrip("\n").split("\t")
        size = int(size)
        campaign = key.split("/", 1)[0]
        if int(head_sizes[tile]) != size:
            raise SystemExit(f"{tile}: HEAD size {head_sizes[tile]} != listing size {size}")
        head = open(os.path.join(hdir, tile + ".head"), "rb").read()
        tail = open(os.path.join(tdir, tile + ".tail"), "rb").read()
        hdr = lazprefix.parse_header(head, laszip)
        table_offset = hdr["table_pointer"]
        if table_offset + len(tail) != size:
            raise SystemExit(f"{tile}: tail length {len(tail)} != size - table offset")
        sizes, used = lazprefix.decode_chunk_table(tail, laszip)
        otp = hdr["offset_to_point_data"]
        n_chunks = -(-hdr["point_count"] // lazprefix.CHUNK_POINTS)
        if len(sizes) != n_chunks or otp + 8 + sum(sizes) != table_offset or used != len(tail):
            raise SystemExit(f"{tile}: chunk table inconsistent with header/file size")
        reason = lazprefix.check_layout(hdr)
        if not reason and hdr["point_count"] < lazprefix.MIN_POINTS:
            reason = f"only {hdr['point_count']} points (< {lazprefix.MIN_POINTS})"
        if reason:
            excl.append((tile, key, size, hdr["version"], hdr["generating_software"],
                         hdr["point_count"], reason))
            continue
        take = min(lazprefix.N_CHUNKS, n_chunks)
        first = sizes[:take]
        eb = lazprefix.extra_bytes_descriptors(hdr)[0]
        keep.append([tile, campaign, key, size, lm, BASE + key, hdr["point_count"], otp,
                     table_offset, n_chunks, take,
                     sum(lazprefix.chunk_points(hdr["point_count"], take)),
                     otp + 8 + sum(first), hashlib.sha256(head[: otp + 8]).hexdigest(),
                     len(tail), hashlib.sha256(tail).hexdigest(),
                     ",".join(repr(s) for s in eb["scale"]), ",".join(map(str, first))])
    with open(os.path.join(out_dir, "sources.tsv"), "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in keep:
            fh.write("\t".join(map(str, r)) + "\n")
    with open(os.path.join(out_dir, "excluded.tsv"), "w", encoding="utf-8") as fh:
        fh.write("tile\tkey\tsize_bytes\tlas_version\tgenerating_software\tpoint_count\treason\n")
        for r in excl:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"# selected={len(keep)} excluded={len(excl)} prefix_points={sum(r[11] for r in keep)} "
          f"prefix_bytes={sum(r[12] for r in keep)} tail_bytes={sum(r[14] for r in keep)}",
          file=sys.stderr)


if __name__ == "__main__":
    if sys.argv[1] == "list":
        list_tiles(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "pin":
        pin(*sys.argv[2:8])
    else:
        raise SystemExit(__doc__)
