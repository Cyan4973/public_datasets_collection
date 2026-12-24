#!/usr/bin/env python3
"""Resolve sources.tsv / excluded.tsv from the bucket listing, header and tail ranges.

Usage:
  resolve_sources.py dedup LISTING.xml > unique.tsv
      unique.tsv: survey, key, size_bytes, last_modified (one row per basename)
  resolve_sources.py pin UNIQUE.tsv HEAD_DIR TAIL_DIR LAZ_DIR OUT_DIR
      HEAD_DIR/<survey>.head = bytes 0..4095, TAIL_DIR/<survey>.tail = bytes
      table_offset..end. Writes OUT_DIR/sources.tsv and OUT_DIR/excluded.tsv.

Dedup: the listing holds 116 .laz keys under pointcloud/<event>/<Before|After>/
but a survey date sits in both one event's After folder and the next event's
Before folder (byte-identical copies, same size). Surveys are keyed on the
basename <yyyymmdd>_<Basin>.laz; the lexicographically first key is used and
all copies must have the same size.

Selection is header-based and content-blind: every unique survey whose
layout passes lazprefix.check_layout (LAS 1.3, compressed PDRF 3, 34-byte
records, scale 0.0001 on all axes, LASzip compressor 2 / 50,000-point chunks /
POINT10 v2 + GPSTIME11 v2 + RGB12 v2). Files failing it go to excluded.tsv.
"""
import collections
import hashlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lazprefix  # noqa: E402

BASE = "https://opentopography.s3.sdsc.edu/dataspace/"
PREFIX = "OTDS.092026.6340.1/pointcloud/"


def dedup(listing):
    x = open(listing, encoding="utf-8").read()
    if "<IsTruncated>false</IsTruncated>" not in x:
        raise SystemExit("listing is truncated")
    items = re.findall(r"<Key>(.*?)</Key><LastModified>(.*?)</LastModified><ETag>.*?</ETag>"
                       r"<Size>(\d+)</Size>", x)
    groups = collections.defaultdict(list)
    for key, lm, size in items:
        if key.startswith(PREFIX) and key.endswith(".laz"):
            groups[key.rsplit("/", 1)[1]].append((key, int(size), lm))
    print(f"# laz keys={sum(len(v) for v in groups.values())} unique surveys={len(groups)}",
          file=sys.stderr)
    for survey in sorted(groups):
        copies = sorted(groups[survey])
        if len({s for _, s, _ in copies}) != 1:
            raise SystemExit(f"{survey}: copies differ in size {copies}")
        key, size, lm = copies[0]
        print(f"{survey}\t{key}\t{size}\t{lm}")


def pin(unique, hdir, tdir, laz_dir, out_dir):
    sys.path.insert(0, laz_dir)
    import laszip
    cols = ["survey", "key", "size_bytes", "last_modified", "url", "generating_software",
            "point_count", "x_scale", "x_offset", "x_min", "x_max", "offset_to_point_data",
            "table_offset", "prefix_bytes", "header_sha256", "tail_bytes", "tail_sha256",
            "chunk_bytes"]
    keep, excl = [], []
    for line in open(unique, encoding="utf-8"):
        survey, key, size, lm = line.rstrip("\n").split("\t")
        size = int(size)
        head = open(os.path.join(hdir, survey + ".head"), "rb").read()
        tail = open(os.path.join(tdir, survey + ".tail"), "rb").read()
        hdr = lazprefix.parse_header(head, laszip)
        table_offset = hdr["table_pointer"]
        if table_offset + len(tail) != size:
            raise SystemExit(f"{survey}: tail length {len(tail)} != size - table offset")
        sizes, used = lazprefix.decode_chunk_table(tail, laszip)
        otp = hdr["offset_to_point_data"]
        n_chunks = -(-hdr["point_count"] // lazprefix.CHUNK_POINTS)
        if len(sizes) != n_chunks or otp + 8 + sum(sizes) != table_offset or used != len(tail):
            raise SystemExit(f"{survey}: chunk table inconsistent with header/file size")
        reason = lazprefix.check_layout(hdr)
        if not reason and hdr["point_count"] < lazprefix.N_CHUNKS * lazprefix.CHUNK_POINTS:
            reason = f"only {hdr['point_count']} points"
        if reason:
            excl.append((survey, key, size, hdr["version"], hdr["generating_software"],
                         hdr["point_count"], round(sum(sizes[:lazprefix.N_CHUNKS]) /
                                                   (lazprefix.N_CHUNKS * lazprefix.CHUNK_POINTS), 2),
                         reason))
            continue
        first = sizes[: lazprefix.N_CHUNKS]
        keep.append([survey, key, size, lm, BASE + key, hdr["generating_software"],
                     hdr["point_count"], repr(hdr["scale"][0]), repr(hdr["offset"][0]),
                     repr(hdr["min"][0]), repr(hdr["max"][0]), otp, table_offset,
                     otp + 8 + sum(first), hashlib.sha256(head[: otp + 8]).hexdigest(),
                     len(tail), hashlib.sha256(tail).hexdigest(), ",".join(map(str, first))])
    with open(os.path.join(out_dir, "sources.tsv"), "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in keep:
            fh.write("\t".join(map(str, r)) + "\n")
    with open(os.path.join(out_dir, "excluded.tsv"), "w", encoding="utf-8") as fh:
        fh.write("survey\tkey\tsize_bytes\tlas_version\tgenerating_software\tpoint_count\t"
                 "first10_chunk_bytes_per_point\treason\n")
        for r in excl:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"# selected={len(keep)} excluded={len(excl)} prefix_bytes="
          f"{sum(r[13] for r in keep)} tail_bytes={sum(r[15] for r in keep)}", file=sys.stderr)


if __name__ == "__main__":
    if sys.argv[1] == "dedup":
        dedup(sys.argv[2])
    elif sys.argv[1] == "pin":
        pin(*sys.argv[2:7])
    else:
        raise SystemExit(__doc__)
