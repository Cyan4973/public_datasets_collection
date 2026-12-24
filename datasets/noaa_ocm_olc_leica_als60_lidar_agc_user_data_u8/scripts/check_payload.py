#!/usr/bin/env python3
"""Download-time validation of the pinned COPC prefixes + chunk-table tails.

  check_payload.py light SOURCES.tsv SAMPLE_ID PREFIX_FILE TAIL_FILE LAZ_DIR
      Structural check of one tile, prints the SHA-256 of the whole prefix:
        * prefix length == prefix_bytes; SHA-256 of bytes
          [0, offset_to_point_data + 8) (header, VLRs, chunk table pointer)
          == header_sha256; tail length and SHA-256 == tail_bytes / tail_sha256;
        * agcprefix.check_layout (LAS 1.4, PDRF 6 / 30-byte records for 8788,
          PDRF 7 / 36-byte records for 6311, COPC info VLR, LASzip compressor 3
          with variable chunks, POINT14 v3 [+ RGB14 v3], scale 0.01);
          pinned point format, record length, point count, offset to point
          data, chunk table pointer and first-EVLR offset;
        * the chunk table decodes to entries whose points sum to the header
          point count and whose bytes span the point region, ends exactly at
          the first EVLR, and whose leading prefix_take() chunks give exactly
          the pinned prefix_chunks / prefix_points / prefix_bytes.
  check_payload.py decode SOURCES.tsv DOWNLOAD_DIR LAZ_DIR JOBS
      Semantic check of every tile (parallel): decode all prefix chunks with
      tools/laz/laszip.py and require the User Data bytes of the WHOLE prefix
      to pass agcprefix.agc_problem (all codes in 100..220, <= 64 distinct).
      A zero- or 255-filled flightline, a 0/1 flag byte or a beamlet ID fails.
      Exit status 1 lists the failing sample ids.
"""
import collections
import hashlib
import os
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agcprefix  # noqa: E402


def read_sources(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l]


def light(sources, sid, prefix_path, tail_path, laz_dir):
    sys.path.insert(0, laz_dir)
    import laszip
    row = [r for r in read_sources(sources) if r["sample_id"] == sid]
    if len(row) != 1:
        raise SystemExit(f"{sid}: not exactly one row in sources.tsv")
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
    hdr = agcprefix.parse_header(prefix, laszip)
    reason = agcprefix.check_layout(hdr, row["project"])
    if reason:
        raise SystemExit(f"layout: {reason}")
    for key, val in (("point_format", hdr["point_format"]),
                     ("record_length", hdr["point_record_length"]),
                     ("point_count", hdr["point_count"]),
                     ("offset_to_point_data", hdr["offset_to_point_data"]),
                     ("table_offset", hdr["table_pointer"]),
                     ("start_of_first_evlr", hdr["start_of_first_evlr"])):
        if int(row[key]) != val:
            raise SystemExit(f"{key} {val} != pinned {row[key]}")
    entries, used = agcprefix.decode_chunk_table(tail, laszip)
    tp = int(row["table_offset"])
    if len(entries) != int(row["n_chunks"]) or tp + used != int(row["start_of_first_evlr"]):
        raise SystemExit("chunk table length / end not as pinned")
    if sum(c for c, _ in entries) != hdr["point_count"] or otp + 8 + sum(b for _, b in entries) != tp:
        raise SystemExit("chunk table does not span the header point count / point region")
    take = agcprefix.prefix_take(entries)
    if (take != int(row["prefix_chunks"])
            or sum(c for c, _ in entries[:take]) != int(row["prefix_points"])
            or otp + 8 + sum(b for _, b in entries[:take]) != int(row["prefix_bytes"])):
        raise SystemExit("prefix chunks / points / bytes not as pinned")
    print(hashlib.sha256(prefix).hexdigest())


def decode_one(args):
    try:
        return _decode_one(args)
    except Exception as exc:  # corrupt chunk: decoder runs off its buffer
        return args[0]["sample_id"], f"decode error {type(exc).__name__}: {exc}", ""


def _decode_one(args):
    row, dl, laz_dir = args
    sys.path.insert(0, laz_dir)
    import laszip
    sid = row["sample_id"]
    prefix = open(os.path.join(dl, "prefixes", sid + ".copc.laz.prefix"), "rb").read()
    tail = open(os.path.join(dl, "tails", sid + ".copc.laz.tail"), "rb").read()
    hdr = agcprefix.parse_header(prefix, laszip)
    _, items = laszip._check_items(hdr)
    rlen = hdr["point_record_length"]
    entries, _ = agcprefix.decode_chunk_table(tail, laszip)
    pos = int(row["offset_to_point_data"]) + 8
    hist = collections.Counter()
    for count, size in entries[: int(row["prefix_chunks"])]:
        rec, _, _ = laszip.decode_layered_chunk(prefix[pos:pos + size] + bytes(64), items, rlen, count)
        hist.update(rec[agcprefix.USER_DATA_OFFSET::rlen])
        pos += size
    n = sum(hist.values())
    bad = agcprefix.agc_problem(list(hist))
    if n != int(row["prefix_points"]):
        bad = bad or f"decoded {n} points != {row['prefix_points']}"
    return sid, bad, (f"n={n} range={min(hist)}..{max(hist)} distinct={len(hist)} "
                      f"zeros={hist.get(0, 0)} ff={hist.get(255, 0)}")


def decode(sources, dl, laz_dir, jobs):
    rows = read_sources(sources)
    rows.sort(key=lambda r: -int(r["prefix_points"]))
    fails = []
    with ProcessPoolExecutor(int(jobs)) as ex:
        for sid, bad, msg in ex.map(decode_one, [(r, dl, laz_dir) for r in rows]):
            print(f"{'FAIL' if bad else 'ok'} {sid} {msg} {bad}", flush=True)
            if bad:
                fails.append(sid)
    if fails:
        raise SystemExit(f"User Data field-identity check failed for: {' '.join(fails)}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "light":
        light(*sys.argv[2:7])
    elif len(sys.argv) > 1 and sys.argv[1] == "decode":
        decode(*sys.argv[2:6])
    else:
        raise SystemExit(__doc__)
