#!/usr/bin/env python3
"""Resolve sources.tsv from the S3 listings, HEAD responses, header and tail ranges.

Usage:
  resolve_sources.py list OUT_TILES.tsv PAGE.xml [PAGE.xml ...]
      every *.copc.laz key of laz/geoid18/8788/ and laz/geoid18/6311/
      -> project, group, sample_id, key, size_bytes, etag, last_modified
  resolve_sources.py select TILES.tsv > selected.tsv
  resolve_sources.py pin SELECTED.tsv HEAD_DIR TAIL_DIR HEADS.tsv LAZ_DIR OUT_SOURCES.tsv
      HEAD_DIR/<sample_id>.head = bytes 0..4095, TAIL_DIR/<sample_id>.tail =
      bytes table_offset..end, HEADS.tsv = sample_id<TAB>Content-Length<TAB>ETag
      from an HTTP HEAD.

Selection (content-blind; never looks at decoded points or User Data):
  * groups: 8788 (one flat folder, 36 tiles), 6311 Delivery_1 and
    Delivery_2 (18 tiles each); 6311 Delivery_3 is excluded (see below);
  * a tile qualifies when its object size is >= 15,000,000 bytes (drops the
    partial edge tiles: 8788 keeps 244/265, 6311 keeps 260/282 and 335/354);
  * in each group, key-sort the qualifying tiles (m of them) and take ranks
    floor((2i+1) m / (2n)), i = 0..n-1 (evenly spaced, deterministic);
  * field-identity exclusions (documented in excluded.tsv): Delivery_3 as a
    whole; EXCLUDE (per tile) replaced by the previous
    qualifying key of the group.
The prefix of each tile is its smallest run of leading whole chunks holding
>= 1,250,000 points (agcprefix.MIN_PREFIX_POINTS).
"""
import hashlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agcprefix  # noqa: E402

BASE = "https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/"
MIN_OBJECT_BYTES = 15_000_000
QUOTA = {("8788", "BR"): 36, ("6311", "D1"): 18, ("6311", "D2"): 18}
# Field-identity exclusions (author-phase probes, see excluded.tsv):
#  * 6311 Delivery_3 is not in QUOTA at all. A survey of chunk 0 of every
#    10th qualifying 6311 tile found unpopulated User Data in 11 of 86
#    Delivery_3 tiles (whole flightlines filled with 0, point source IDs about
#    363-474, or with 255, IDs 803-807) and in none of 59 Delivery_1/2 tiles.
#  * EXCLUDE: individual tiles failing probe_user_data.py; an excluded tile
#    is replaced by the previous qualifying key of its group (key order).
EXCLUDE = {
    "6311_D2_45122B4421": "User Data = 0 on 13,565 of the first 58,302 points (flightlines with "
                          "point source IDs 469-471, the Delivery_3 unpopulated-AGC lineage "
                          "overlapping the Delivery_2 edge); lines 183-192 read 138-157.",
}


def list_tiles(out, pages):
    rows = {}
    for path in pages:
        x = open(path, encoding="utf-8").read()
        for c in re.findall(r"<Contents>(.*?)</Contents>", x, re.S):
            key = re.search(r"<Key>(.*?)</Key>", c).group(1)
            if not key.endswith(".copc.laz"):
                continue
            size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
            etag = re.search(r"<ETag>(.*?)</ETag>", c).group(1).replace("&quot;", "").strip('"')
            lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
            parts = key.split("/")
            project = parts[2]
            if project == "8788" and len(parts) == 4:
                group = "BR"
            elif project == "6311" and len(parts) == 5 and parts[3].startswith("Delivery_"):
                group = "D" + parts[3][len("Delivery_"):]
            else:
                raise SystemExit(f"unexpected key layout {key}")
            name = parts[-1][: -len(".copc.laz")]
            sid = f"{project}_{name}" if group == "BR" else f"{project}_{group}_{name}"
            if sid in rows and rows[sid][3] != key:
                raise SystemExit(f"duplicate sample id {sid}")
            rows[sid] = (project, group, sid, key, size, etag, lm)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("project\tgroup\tsample_id\tkey\tsize_bytes\tetag\tlast_modified\n")
        for sid in sorted(rows, key=lambda s: rows[s][3]):
            fh.write("\t".join(map(str, rows[sid])) + "\n")
    counts = {}
    for r in rows.values():
        counts[(r[0], r[1])] = counts.get((r[0], r[1]), 0) + 1
    print(f"# copc keys per group: {sorted(counts.items())}", file=sys.stderr)


def read_tsv(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l]


def select(tiles):
    rows = read_tsv(tiles)
    print("project\tgroup\tsample_id\tkey\tsize_bytes\tetag\tlast_modified")
    for (project, group), n in QUOTA.items():
        pool = sorted((r for r in rows if r["project"] == project and r["group"] == group
                       and int(r["size_bytes"]) >= MIN_OBJECT_BYTES), key=lambda r: r["key"])
        m = len(pool)
        if m < n:
            raise SystemExit(f"{project}/{group}: only {m} qualifying tiles")
        taken = set()
        for i in range(n):
            j = ((2 * i + 1) * m) // (2 * n)
            while pool[j]["sample_id"] in EXCLUDE or pool[j]["sample_id"] in taken:
                if pool[j]["sample_id"] in EXCLUDE:
                    print(f"# excluded {pool[j]['sample_id']}: {EXCLUDE[pool[j]['sample_id']]}",
                          file=sys.stderr)
                j = (j - 1) % m
            r = pool[j]
            taken.add(r["sample_id"])
            print("\t".join(r[c] for c in ("project", "group", "sample_id", "key", "size_bytes",
                                            "etag", "last_modified")))
        print(f"# {project}/{group}: {n} of {m} qualifying", file=sys.stderr)


def pin(selected, hdir, tdir, heads_tsv, laz_dir, out):
    sys.path.insert(0, laz_dir)
    import laszip
    heads = {}
    for line in open(heads_tsv, encoding="utf-8"):
        if line.strip():
            sid, clen, etag = line.rstrip("\n").split("\t")
            heads[sid] = (int(clen), etag)
    cols = ["sample_id", "project", "group", "key", "url", "size_bytes", "etag", "last_modified",
            "point_format", "record_length", "point_count", "offset_to_point_data",
            "table_offset", "start_of_first_evlr", "n_chunks", "prefix_chunks", "prefix_points",
            "prefix_bytes", "header_sha256", "tail_bytes", "tail_sha256", "generating_software"]
    keep = []
    for r in read_tsv(selected):
        sid, size = r["sample_id"], int(r["size_bytes"])
        if heads[sid] != (size, r["etag"]):
            raise SystemExit(f"{sid}: HEAD {heads[sid]} != listing ({size}, {r['etag']})")
        head = open(os.path.join(hdir, sid + ".head"), "rb").read()
        tail = open(os.path.join(tdir, sid + ".tail"), "rb").read()
        hdr = agcprefix.parse_header(head, laszip)
        reason = agcprefix.check_layout(hdr, r["project"])
        if reason:
            raise SystemExit(f"{sid}: layout {reason}")
        tp = hdr["table_pointer"]
        if tp + len(tail) != size:
            raise SystemExit(f"{sid}: tail length {len(tail)} != size - table offset")
        entries, used = agcprefix.decode_chunk_table(tail, laszip)
        otp = hdr["offset_to_point_data"]
        if otp + 8 + sum(b for _, b in entries) != tp:
            raise SystemExit(f"{sid}: chunk byte sizes do not span the point region")
        if sum(c for c, _ in entries) != hdr["point_count"]:
            raise SystemExit(f"{sid}: chunk point counts != header point count")
        if tp + used != hdr["start_of_first_evlr"]:
            raise SystemExit(f"{sid}: chunk table does not end at the first EVLR")
        take = agcprefix.prefix_take(entries)
        keep.append([sid, r["project"], r["group"], r["key"], BASE + r["key"], size, r["etag"],
                     r["last_modified"], hdr["point_format"], hdr["point_record_length"],
                     hdr["point_count"], otp, tp, hdr["start_of_first_evlr"], len(entries), take,
                     sum(c for c, _ in entries[:take]),
                     otp + 8 + sum(b for _, b in entries[:take]),
                     hashlib.sha256(head[: otp + 8]).hexdigest(), len(tail),
                     hashlib.sha256(tail).hexdigest(), hdr["generating_software"]])
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for k in keep:
            fh.write("\t".join(map(str, k)) + "\n")
    print(f"# pinned={len(keep)} prefix_points={sum(k[16] for k in keep)} "
          f"prefix_bytes={sum(k[17] for k in keep)} tail_bytes={sum(k[19] for k in keep)}",
          file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    if sys.argv[1] == "list":
        list_tiles(sys.argv[2], sys.argv[3:])
    elif sys.argv[1] == "select":
        select(sys.argv[2])
    elif sys.argv[1] == "pin":
        pin(*sys.argv[2:8])
    else:
        raise SystemExit(__doc__)
