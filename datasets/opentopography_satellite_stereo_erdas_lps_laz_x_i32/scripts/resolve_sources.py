#!/usr/bin/env python3
"""Resolve sources.tsv / excluded.tsv from bucket listings, header and tail ranges.

Usage:
  resolve_sources.py keys LISTING.xml... > keys.tsv
      keys.tsv: key, size_bytes, last_modified for every .laz/.las object
      under <dataset>/pointcloud/ (listings must not be truncated)
  resolve_sources.py select KEYS.tsv HEAD_DIR LAZ_DIR OUT_DIR
      HEAD_DIR/<basename>.head = bytes 0..4095 of every key. Writes
      OUT_DIR/selected.tsv (key, size, table_pointer; table_pointer is empty
      for uncompressed LAS) and OUT_DIR/excluded.tsv.
  resolve_sources.py pin KEYS.tsv HEAD_DIR TAIL_DIR LAZ_DIR OUT_DIR
      TAIL_DIR/<basename>.tail = bytes table_offset..end of every selected
      compressed file. Writes OUT_DIR/sources.tsv; tail_bytes there is the
      length of the chunk table alone (kz_east_utm.laz carries a LAStools
      LASindex EVLR after its chunk table, which is not fetched).

Selection is header-based and content-blind:
  * the dataset must be one of the seven CC BY 4.0 'Point clouds derived from
    satellite imagery' DataSpace datasets (DATASETS below; DataCite rights
    checked 2026-12-24). Urji (OTDS.022019.32637.4, the only other ERDAS file
    at 0.001 m in the bucket) has DataCite rights 'Not Provided';
  * generating_software starts with 'ERDAS IMAGINE' and the X and Y scales
    are exactly 0.001 (lazprefix.check_layout), PDRF 0 or 2, LAS 1.2/1.3,
    LASzip compressor 2 with fixed 50,000-point chunks (or uncompressed LAS),
    >= 2,000,000 points;
  * EXCLUDE_FILES: uzbek_merged.las (X-sorted merge product, probe evidence).
Each selected file is assigned to a series by its header LAS version (1.3 or
1.2: two ERDAS export variants with different point-order regimes).
"""
import hashlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lazprefix  # noqa: E402

BASE = "https://opentopography.s3.sdsc.edu/dataspace/"
DATASETS = {
    "OTDS.082023.32646.1": ("10.5069/G9SJ1HSG", "Changma, China (Pleiades 2015)"),
    "OTDS.082023.32643.6": ("10.5069/G9J101D1", "Karakudzhur, Kyrgyzstan (Pleiades 2018)"),
    "OTDS.082023.32643.7": ("10.5069/G98G8HXK", "Naryn, Kyrgyzstan (Pleiades 2018)"),
    "OTDS.092023.32638.1": ("10.5069/G9H13076", "Salyan, Azerbaijan (Pleiades 2021)"),
    "OTDS.102023.32649.1": ("10.5069/G93R0R3W", "Weinan, China (Pleiades 2013)"),
    "OTDS.082023.32643.5": ("10.5069/G9NS0S3M", "At-Bashi, Kyrgyzstan (Pleiades 2018)"),
    "OTDS.072023.32641.1": ("10.5069/G9KW5D8M", "Ugam-Chatkal, Uzbekistan (Pleiades 2015)"),
}
# Files passing the header rule but excluded on probe evidence (2026-12-24).
EXCLUDE_FILES = {
    "uzbek_merged.las": "uncompressed merge product whose points are sorted by X (all 199,999 "
                        "X steps of the first 200,000 points are >= 0; zlib ratio 3.0 vs 1.4-2.1 "
                        "for the native-order exports): not the native ERDAS export order",
}
NOT_SERIES = {
    "OTDS.022019.32637.4": "Urji, Ethiopia: DataCite 10.5069/G9W0941H rights 'Not Provided'",
}


def base(key):
    return key.rsplit("/", 1)[1]


def read_keys(path):
    out = []
    for line in open(path, encoding="utf-8"):
        key, size, lm = line.rstrip("\n").split("\t")
        out.append((key, int(size), lm))
    return out


def keys(listings):
    for path in listings:
        x = open(path, encoding="utf-8").read()
        if "<IsTruncated>false</IsTruncated>" not in x:
            raise SystemExit(f"{path}: listing is truncated")
        for key, lm, size in re.findall(r"<Key>(.*?)</Key><LastModified>(.*?)</LastModified>"
                                        r"<ETag>.*?</ETag><Size>(\d+)</Size>", x):
            key = key.replace("&amp;", "&")
            if "/pointcloud/" in key and key.lower().endswith((".laz", ".las")):
                print(f"{key}\t{size}\t{lm}")


def classify(key, hdr):
    ds = key.split("/", 1)[0]
    reason = lazprefix.check_layout(hdr)
    if not reason and base(key) in EXCLUDE_FILES:
        return EXCLUDE_FILES[base(key)]
    if reason or ds in DATASETS:
        return reason
    return NOT_SERIES.get(ds, "not one of the seven CC BY 4.0 satellite-series datasets")


def select(keys_tsv, hdir, laz_dir, out_dir):
    sys.path.insert(0, laz_dir)
    import laszip
    sel, excl = [], []
    for key, size, _lm in read_keys(keys_tsv):
        head = open(os.path.join(hdir, base(key) + ".head"), "rb").read()
        hdr = lazprefix.parse_header(head, laszip)
        reason = classify(key, hdr)
        if reason:
            excl.append((key, size, hdr["version"], lazprefix.software(hdr), hdr["point_format"],
                         hdr["point_count"], f"{hdr['scale'][0]!r}/{hdr['scale'][1]!r}", reason))
        else:
            sel.append((key, size, "" if hdr["table_pointer"] is None else hdr["table_pointer"]))
    with open(os.path.join(out_dir, "selected.tsv"), "w", encoding="utf-8") as fh:
        for r in sel:
            fh.write("\t".join(map(str, r)) + "\n")
    with open(os.path.join(out_dir, "excluded.tsv"), "w", encoding="utf-8") as fh:
        fh.write("key\tsize_bytes\tlas_version\tgenerating_software\tpoint_format\tpoint_count\t"
                 "xy_scale\treason\n")
        for r in excl:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"# selected={len(sel)} excluded={len(excl)}", file=sys.stderr)


def pin(keys_tsv, hdir, tdir, laz_dir, out_dir):
    sys.path.insert(0, laz_dir)
    import laszip
    cols = ["file", "key", "doi", "size_bytes", "last_modified", "url", "generating_software",
            "las_version", "point_format", "record_length", "compressed", "point_count",
            "x_scale", "x_offset", "x_min", "x_max", "offset_to_point_data", "table_offset",
            "prefix_bytes", "header_sha256", "tail_bytes", "tail_sha256", "chunk_bytes"]
    rows = []
    for key, size, lm in read_keys(keys_tsv):
        head = open(os.path.join(hdir, base(key) + ".head"), "rb").read()
        hdr = lazprefix.parse_header(head, laszip)
        if classify(key, hdr):
            continue
        otp = hdr["offset_to_point_data"]
        rlen = hdr["point_record_length"]
        if hdr["compressed"]:
            tail = open(os.path.join(tdir, base(key) + ".tail"), "rb").read()
            table_offset = hdr["table_pointer"]
            if table_offset + len(tail) != size:
                raise SystemExit(f"{key}: tail length {len(tail)} != size - table offset")
            sizes, used = lazprefix.decode_chunk_table(tail, laszip)
            n_chunks = -(-hdr["point_count"] // lazprefix.CHUNK_POINTS)
            if len(sizes) != n_chunks or otp + 8 + sum(sizes) != table_offset or used > len(tail):
                raise SystemExit(f"{key}: chunk table inconsistent with header/file size")
            trailing = tail[used:]
            if trailing and not lazprefix.is_lasindex_evlr(trailing):
                raise SystemExit(f"{key}: {len(trailing)} unexplained bytes after the chunk table")
            first = sizes[: lazprefix.N_CHUNKS]
            prefix = otp + 8 + sum(first)
            hblock = otp + 8
            tail_bytes, tail_sha, chunk_bytes = used, hashlib.sha256(tail[:used]).hexdigest(), \
                ",".join(map(str, first))
        else:
            if otp + hdr["point_count"] * rlen > size:
                raise SystemExit(f"{key}: LAS file shorter than its point records")
            table_offset, prefix, hblock = "", otp + lazprefix.NPTS * rlen, otp
            tail_bytes, tail_sha, chunk_bytes = 0, "", ""
        rows.append([base(key), key, DATASETS[key.split("/", 1)[0]][0], size, lm, BASE + key,
                     lazprefix.software(hdr), hdr["version"], hdr["point_format"], rlen,
                     int(hdr["compressed"]), hdr["point_count"], repr(hdr["scale"][0]),
                     repr(hdr["offset"][0]), repr(hdr["min"][0]), repr(hdr["max"][0]), otp,
                     table_offset, prefix, hashlib.sha256(head[:hblock]).hexdigest(),
                     tail_bytes, tail_sha, chunk_bytes])
    if len({r[0] for r in rows}) != len(rows):
        raise SystemExit("duplicate basenames")
    with open(os.path.join(out_dir, "sources.tsv"), "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"# pinned={len(rows)} prefix_bytes={sum(r[18] for r in rows)} "
          f"tail_bytes={sum(r[20] for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    if sys.argv[1] == "keys":
        keys(sys.argv[2:])
    elif sys.argv[1] == "select":
        select(*sys.argv[2:6])
    elif sys.argv[1] == "pin":
        pin(*sys.argv[2:7])
    else:
        raise SystemExit(__doc__)
