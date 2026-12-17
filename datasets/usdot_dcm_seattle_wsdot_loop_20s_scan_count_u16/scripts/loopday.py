"""Build-side streaming parser and loop-day QC (stdlib only).

parse_member(lines, date, mainline) consumes the byte lines of one daily
WSDOT_20Sec-YYYY-MM-DD.csv member (CRLF, header
LOOPID,HHMMSS,YYYYMMDD,has_data,scan_count,flag,volume) and returns
({loop_id: LoopDay}, line_stats). Only rows whose LOOPID is in `mainline`
(set of decimal strings) are parsed; other rows are counted and skipped.

evaluate(ld) returns (reason, metrics); reason is None when the loop-day is
kept. Reasons are tested in a fixed order (see REASONS).
"""

import os
import sys
from array import array
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402

REASONS = ["malformed", "time_grid", "no_data", "out_of_range", "hard_flag",
           "flag_share", "fill", "stuck", "low_distinct", "lattice3_class",
           "coarse_lattice"]
# Applied per day after evaluate(), in ascending LOOPID order:
# "duplicate_of_lower_loopid" (byte-identical) then
# "near_duplicate_of_lower_loopid" (near_dup_share, same cabinet/direction).


def near_dup_share(a, b):
    """(# i with a[i] == b[i] != 0) / (# i with a[i] or b[i] non-zero)."""
    both = either = 0
    for x, y in zip(a, b):
        if x or y:
            either += 1
            if x == y:
                both += 1
    return both / either if either else 0.0


def dip_counts(cnt):
    """Lattice-agnostic dip test on a value histogram (Counter value -> rows).
    Returns (eligible, dips) over v in DIP_V_MIN..DIP_V_MAX (integers only)."""
    h = pins.DIP_HALF_WINDOW
    eligible = dips = 0
    for v in range(pins.DIP_V_MIN, pins.DIP_V_MAX + 1):
        s = sum(cnt.get(u, 0) for u in range(v - h, v + h + 1) if u != v)
        if s >= pins.DIP_MIN_WINDOW_SUM:
            eligible += 1
            if pins.DIP_RATIO_DEN * cnt.get(v, 0) < s:
                dips += 1
    return eligible, dips


_GRID = [g.encode() for g in pins.time_grid()]
_SOFT = {f.encode() for f in pins.SOFT_FLAGS}


class LoopDay:
    __slots__ = ("scan", "n", "malformed", "grid_bad", "no_data", "hard_flag",
                 "flagged", "out_of_range")

    def __init__(self):
        self.scan = array("H")
        self.n = 0
        self.malformed = False
        self.grid_bad = False
        self.no_data = False
        self.hard_flag = False
        self.flagged = 0
        self.out_of_range = False


def parse_member(lines, date, mainline):
    it = iter(lines)
    header = next(it, b"").rstrip(b"\r\n")
    if header.decode("ascii", "replace") != pins.CSV_HEADER:
        raise ValueError("unexpected header %r" % header[:80])
    date_b = date.encode()
    mainline_b = {m.encode() for m in mainline}
    loops = {}
    total = 0
    kept_rows = 0
    for raw in it:
        total += 1
        c = raw.find(b",")
        lid = raw[:c]
        if lid not in mainline_b:
            continue
        kept_rows += 1
        ld = loops.get(lid)
        if ld is None:
            ld = loops[lid] = LoopDay()
        p = raw.rstrip(b"\r\n").split(b",")
        idx = ld.n
        ld.n = idx + 1
        if len(p) != 7:
            ld.malformed = True
            continue
        if idx >= pins.ROWS_PER_DAY or p[1] != _GRID[idx] or p[2] != date_b:
            ld.grid_bad = True
        if p[3] != b"1":
            ld.no_data = True
            ld.scan.append(0)  # placeholder only; the loop-day is rejected
            continue
        f = p[5]
        if f != b"0":
            ld.flagged += 1
            if f not in _SOFT:
                ld.hard_flag = True
        s = p[4]
        if not s.isdigit():
            ld.malformed = True
            continue
        v = int(s)
        if v > pins.SCANS_PER_INTERVAL:
            ld.out_of_range = True
            v = 0  # placeholder only; the loop-day is rejected
        ld.scan.append(v)
    out = {int(k): v for k, v in loops.items()}
    return out, {"lines": total, "mainline_rows": kept_rows}


def evaluate(ld):
    """Return (reason or None, metrics dict)."""
    if ld.malformed:
        return "malformed", {}
    if ld.grid_bad or ld.n != pins.ROWS_PER_DAY:
        return "time_grid", {}
    if ld.no_data:
        return "no_data", {}
    if len(ld.scan) != pins.ROWS_PER_DAY:
        return "malformed", {}
    if ld.out_of_range:
        return "out_of_range", {}
    if ld.hard_flag:
        return "hard_flag", {}
    if ld.flagged > pins.MAX_FLAGGED_ROWS:
        return "flag_share", {"flagged_rows": ld.flagged}
    sc = ld.scan
    cnt = Counter(sc)
    top_value, top_n = cnt.most_common(1)[0]
    m = {"flagged_rows": ld.flagged, "zero_share": cnt.get(0, 0) / len(sc),
         "top_share": top_n / len(sc), "distinct": len(cnt)}
    if top_n >= pins.MAX_TOP_VALUE_SHARE * len(sc):
        return "fill", m
    run = best = 1
    prev = sc[0]
    for v in sc[1:]:
        if v == prev and v != 0:
            run += 1
            if run > best:
                best = run
        else:
            run = 1
        prev = v
    m["max_nonzero_run"] = best
    if best >= pins.MAX_NONZERO_RUN:
        return "stuck", m
    if len(cnt) < pins.MIN_DISTINCT:
        return "low_distinct", m
    nz = len(sc) - cnt.get(0, 0)
    m3 = sum(n for v, n in cnt.items() if v and v % 3 == 0) / nz
    m["mult3_share_nonzero"] = m3
    if m3 > pins.MAX_MULT3_SHARE:
        return "lattice3_class", m
    m21 = sum(n for v, n in cnt.items() if v and v % 21 == 0) / nz
    m7 = sum(n for v, n in cnt.items() if v and v % 7 in (0, 1)) / nz
    m["mult21_share_nonzero"] = m21
    m["mod7_01_share_nonzero"] = m7
    eligible, dips = dip_counts(cnt)
    m["dip_eligible"] = eligible
    m["dip_count"] = dips
    m["dip_fraction"] = dips / eligible if eligible else 0.0
    if m21 > pins.MAX_MULT21_SHARE or m7 > pins.MAX_MOD7_01_SHARE:
        return "coarse_lattice", m
    if eligible > 0 and pins.MAX_DIP_DEN * dips > pins.MAX_DIP_NUM * eligible:
        return "coarse_lattice", m
    m["min"] = min(sc)
    m["max"] = max(sc)
    return None, m
