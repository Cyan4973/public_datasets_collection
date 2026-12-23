#!/usr/bin/env python3
"""Resolve nested daily members from tail bytes of AEMO monthly SPARSE archive zips.

Used by discover.sh only. Input on stdin: TSV lines (outer_name, outer_size,
tail_path); arguments: the day-of-month list to keep. Output: scripts/members.tsv,
one line per nested daily zip member to range-fetch.

Each monthly ARCHIVE zip (PUBLIC_NEXT_DAY_OFFER_ENERGY_SPARSE_<YYYYMM01>.zip)
stores one deflated daily zip per trading day back to back. The central
directory gives each member's local-header offset, compressed size, CRC32 and
uncompressed size; the range to fetch is [offset, next_member_offset) (the last
member ends at the central-directory offset). Members carry no data descriptor
(flag bit 3 clear) and use deflate (method 8); both are asserted.
"""
from __future__ import annotations

import argparse
import re
import struct
import sys

OUTER_RE = re.compile(r"^PUBLIC_NEXT_DAY_OFFER_ENERGY_SPARSE_(\d{6})01\.zip$")
NAME_RE = re.compile(r"^PUBLIC_NEXT_DAY_OFFER_ENERGY_SPARSE_(\d{8})_(\d{16})\.zip$")


def parse_tail(tail: bytes, total_size: int):
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise SystemExit("no EOCD in tail")
    n_entries, cd_size, cd_off = struct.unpack("<HII", tail[eocd + 10:eocd + 20])
    tail_start = total_size - len(tail)
    if cd_off + cd_size != tail_start + eocd:
        raise SystemExit(f"EOCD inconsistent with listed size {total_size}")
    p = cd_off - tail_start
    if p < 0:
        raise SystemExit("central directory not inside fetched tail")
    entries = []
    for _ in range(n_entries):
        (sig, _vm, _vn, flag, method, _t, _d, crc, csize, usize, nl, el, cl, _dn, _ia, _ea,
         lho) = struct.unpack("<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        if sig != 0x02014B50:
            raise SystemExit("bad central directory signature")
        name = tail[p + 46:p + 46 + nl].decode("ascii")
        if flag & 0x0008 or method != 8:
            raise SystemExit(f"unexpected flag/method for {name}: {flag} {method}")
        entries.append(dict(name=name, crc=crc, csize=csize, usize=usize, lho=lho))
        p += 46 + nl + el + cl
    entries.sort(key=lambda e: e["lho"])
    for i, e in enumerate(entries):
        end = entries[i + 1]["lho"] if i + 1 < len(entries) else cd_off
        e["range_len"] = end - e["lho"]
        if e["range_len"] < 30 + len(e["name"]) + e["csize"]:
            raise SystemExit(f"range too short for {e['name']}")
    return entries


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", required=True, help="comma-separated day-of-month list, e.g. 01,05,09")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    days = sorted(set(args.days.split(",")))
    rows = []
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        outer, size, tail_path = line.split("\t")
        om = OUTER_RE.match(outer)
        if not om:
            raise SystemExit(f"unexpected outer zip name {outer}")
        with open(tail_path, "rb") as fh:
            tail = fh.read()
        seen = set()
        for e in parse_tail(tail, int(size)):
            m = NAME_RE.match(e["name"])
            if not m:
                raise SystemExit(f"unexpected member name {e['name']}")
            tdate = m.group(1)
            if tdate[:6] != om.group(1):
                raise SystemExit(f"member {e['name']} outside month of {outer}")
            if tdate in seen:
                raise SystemExit(f"duplicate trading day {tdate} in {outer}")
            seen.add(tdate)
            if tdate[6:] not in days:
                continue
            rows.append((tdate, outer, int(size), e["name"], e["lho"], e["range_len"],
                         f"{e['crc']:08x}", e["usize"], e["csize"]))
        missing = [d for d in days if om.group(1) + d not in seen]
        if missing:
            raise SystemExit(f"{outer} lacks trading days {missing}")
    rows.sort()
    with open(args.out, "w") as out:
        out.write("# trading_date\touter_zip\touter_size\tmember\toffset\trange_len\tcrc32"
                  "\tinner_zip_size\tdeflated_size\n")
        for r in rows:
            out.write("\t".join(str(x) for x in r) + "\n")
    print(f"members={len(rows)} range_bytes={sum(r[5] for r in rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
