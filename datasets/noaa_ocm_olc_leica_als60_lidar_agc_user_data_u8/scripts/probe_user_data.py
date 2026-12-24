#!/usr/bin/env python3
"""Discovery-time field-identity probe (run by discover.sh, not by download.sh).

For every row of sources.tsv: range-fetch (with curl) bytes 0 .. end of the
smallest run of leading chunks holding >= PROBE_POINTS points, decode them
with tools/laz/laszip.py and test the User Data bytes with
agcprefix.agc_problem (band 100..220, <= 64 distinct codes). Tiles whose
first chunk alone exceeds MAX_PROBE_BYTES are skipped here (download.sh still
checks their full prefix). Prints one line per tile; failing tiles are the
ones listed in resolve_sources.EXCLUDE.
Usage: probe_user_data.py SOURCES.tsv TAIL_DIR PROBE_DIR LAZ_DIR [JOBS]
"""
import collections
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agcprefix  # noqa: E402

PROBE_POINTS = 50_000
MAX_PROBE_BYTES = 20_000_000


def probe(args):
    row, tail_dir, probe_dir, laz_dir = args
    sys.path.insert(0, laz_dir)
    import laszip
    sid = row["sample_id"]
    tail = open(os.path.join(tail_dir, sid + ".tail"), "rb").read()
    entries, _ = agcprefix.decode_chunk_table(tail, laszip)
    otp = int(row["offset_to_point_data"])
    k = pts = nbytes = 0
    while pts < PROBE_POINTS and k < len(entries):
        pts += entries[k][0]
        nbytes += entries[k][1]
        k += 1
    if nbytes > MAX_PROBE_BYTES:
        return sid, f"SKIP first chunks {nbytes} bytes > {MAX_PROBE_BYTES}"
    path = os.path.join(probe_dir, f"{sid}.lead")
    end = otp + 8 + nbytes
    if not (os.path.exists(path) and os.path.getsize(path) == end):
        subprocess.run(["curl", "-fsS", "--max-time", "300", "-r", f"0-{end - 1}", "-o", path,
                        row["url"]], check=True)
    raw = open(path, "rb").read()
    hdr = agcprefix.parse_header(raw, laszip)
    _, items = laszip._check_items(hdr)
    rlen = hdr["point_record_length"]
    pos = otp + 8
    ud = bytearray()
    for count, size in entries[:k]:
        rec, _, _ = laszip.decode_layered_chunk(raw[pos:pos + size] + bytes(64), items, rlen, count)
        ud += rec[agcprefix.USER_DATA_OFFSET::rlen]
        pos += size
    cnt = collections.Counter(ud)
    bad = agcprefix.agc_problem(list(cnt))
    return sid, (f"{'FAIL' if bad else 'ok'} n={len(ud)} range={min(ud)}..{max(ud)} "
                 f"distinct={len(cnt)} zeros={cnt.get(0, 0)} {bad}")


def main():
    sources, tail_dir, probe_dir, laz_dir = sys.argv[1:5]
    jobs = int(sys.argv[5]) if len(sys.argv) > 5 else 32
    os.makedirs(probe_dir, exist_ok=True)
    lines = open(sources, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    rows = [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l]
    fails = 0
    with ProcessPoolExecutor(jobs) as ex:
        for sid, msg in ex.map(probe, [(r, tail_dir, probe_dir, laz_dir) for r in rows]):
            print(sid, msg)
            fails += msg.startswith("FAIL")
    print(f"# probe failures: {fails}")


if __name__ == "__main__":
    main()
