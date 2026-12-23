#!/usr/bin/env python3
"""Semantic validation of one range-fetched nested SPARSE member (download.sh).

Fully stream-inflates both zip layers (CRC32 + size of the daily zip and of the
CSV) and runs offer_stream.scan_lines over every line: C header names
NEXT_DAY_OFFER_ENERGY_SPARSE, I,BIDS,BIDOFFERPERIOD_SPARSE,2 header carries the
needed columns, every SPARSE D row has the header's field count, BIDTYPE ENERGY,
TRADINGDATE equal to the pinned trading day, 1 <= PERIODID <= PERIODIDTO <= 288,
DIRECTION GEN or LOAD and an integer MAXAVAIL in 0..65535, and the
C,"END OF REPORT",<n> trailer matches the line count.
"""
from __future__ import annotations

import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import offer_stream  # noqa: E402


def main() -> int:
    path, member, crc, inner_size, trading_date = sys.argv[1:6]
    try:
        vals, st = offer_stream.scan_member(path, member, crc, int(inner_size), trading_date)
    except offer_stream.MemberError as exc:
        print(f"INVALID member={member}: {exc}", file=sys.stderr)
        return 1
    print(f"ok member={member} csv_bytes={st['csv_size']} sparse_rows={st['sparse_rows']} "
          f"gen_rows={st['gen_rows']} load_rows={st['load_rows']} gen_maxavail={min(vals)}..{max(vals)} "
          f"published={st['published']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
