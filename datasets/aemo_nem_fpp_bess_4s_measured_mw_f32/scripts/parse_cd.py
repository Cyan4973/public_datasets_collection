#!/usr/bin/env python3
"""Resolve nested daily members from tail bytes of AEMO weekly FPPMW archive zips.

Used by discover.sh only. Input: a TSV of (weekly_name, weekly_size, tail_path)
lines on stdin plus the trading-file date range; output: scripts/members.tsv
with one line per nested daily zip member to range-fetch.

Each weekly ARCHIVE zip (PUBLIC_NEXT_DAY_FPPMW[_2]_<YYYYMMDD>.zip) stores seven
daily zips (method 8 deflate) back to back. The central directory gives each
member's local-header offset, compressed size, CRC32 and uncompressed size; the
range to fetch is [offset, next_member_offset) (the last member ends at the
central directory offset). Members carry no data descriptor (flag bit 3 clear),
which is asserted.
"""
from __future__ import annotations

import argparse
import re
import struct
import sys

NAME_RE = re.compile(r"^PUBLIC_NEXT_DAY_(FPPMW|FPPMW_2)_(\d{8})(\d{6})?_(\d{16})\.zip$")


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
    ap.add_argument("--first-file-date", required=True)
    ap.add_argument("--last-file-date", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    rows = []
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        weekly, size, tail_path = line.split("\t")
        with open(tail_path, "rb") as fh:
            tail = fh.read()
        for e in parse_tail(tail, int(size)):
            m = NAME_RE.match(e["name"])
            if not m:
                raise SystemExit(f"unexpected member name {e['name']}")
            report, fdate = m.group(1), m.group(2)
            if not (args.first_file_date <= fdate <= args.last_file_date):
                continue
            half = "h1" if report == "FPPMW" else "h2"
            rows.append((fdate, half, weekly, int(size), e["name"], e["lho"], e["range_len"],
                         f"{e['crc']:08x}", e["usize"], e["csize"]))
    rows.sort()
    keys = [(r[0], r[1]) for r in rows]
    if len(set(keys)) != len(keys):
        raise SystemExit("duplicate (file_date, half) members")
    with open(args.out, "w") as out:
        out.write("# file_date\thalf\tweekly_zip\tweekly_size\tmember\toffset\trange_len\tcrc32\tinner_zip_size\tdeflated_size\n")
        for r in rows:
            out.write("\t".join(str(x) for x in r) + "\n")
    print(f"members={len(rows)} range_bytes={sum(r[6] for r in rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
