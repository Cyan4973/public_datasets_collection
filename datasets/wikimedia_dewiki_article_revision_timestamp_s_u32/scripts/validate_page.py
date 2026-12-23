#!/usr/bin/env python3
"""Validate one complete page-history file (one API response per line).

Usage: validate_page.py <page.jsonl> <rank> <pageid> <mostrevisions_value>

Checks the whole continuation chain (every line but the last carries an
rvcontinue whose timestamp equals the first timestamp of the next line, the
last line is batchcomplete without continue), that timestamps are
non-decreasing and inside [2001-01-01, cutoff], and that the revision count
is plausible against the pinned Mostrevisions value. Prints one JSON summary
line; exits non-zero on chain/order/range violations.
"""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def ts_key(ts):  # "2002-10-01T22:33:58Z" -> "20021001223358"
    return ts[0:4] + ts[5:7] + ts[8:10] + ts[11:13] + ts[14:16] + ts[17:19]


def main():
    path, rank, pageid, value = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
    cutoff_key = ts_key(common.CUTOFF_ISO)
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    if lines[-1] != "":
        sys.exit(f"{path}: missing final newline (truncated file)")
    lines = lines[:-1]
    if not lines:
        sys.exit(f"{path}: empty")
    count = 0
    hidden = 0
    prev = None
    expect_first = None
    first = last = None
    title = None
    for i, line in enumerate(lines):
        d = json.loads(line)
        if "error" in d or "warnings" in d:
            sys.exit(f"{path}: line {i} carries error/warnings")
        (p,) = d["query"]["pages"]
        if p.get("pageid") != pageid or p.get("ns") != 0 or p.get("missing") or p.get("invalid"):
            sys.exit(f"{path}: line {i} bad page block")
        title = p.get("title")
        revs = p["revisions"]
        stamps = [r["timestamp"] for r in revs if "timestamp" in r]
        hidden += len(revs) - len(stamps)
        if expect_first is not None and "timestamp" in revs[0] and ts_key(revs[0]["timestamp"]) != expect_first:
            sys.exit(f"{path}: line {i} first timestamp {revs[0]['timestamp']} != rvcontinue {expect_first}")
        for ts in stamps:
            k = ts_key(ts)
            if prev is not None and k < prev:
                sys.exit(f"{path}: timestamps decrease at line {i}: {ts}")
            if k > cutoff_key:
                sys.exit(f"{path}: timestamp {ts} after cutoff")
            prev = k
        if stamps:
            first = first or stamps[0]
            last = stamps[-1]
        count += len(stamps)
        is_last = i == len(lines) - 1
        cont = d.get("continue")
        if is_last:
            if cont is not None or d.get("batchcomplete") is not True:
                sys.exit(f"{path}: chain truncated (last line still continues)")
        else:
            if cont is None or "rvcontinue" not in cont:
                sys.exit(f"{path}: chain broken at line {i} (no rvcontinue)")
            if len(revs) != 500:
                sys.exit(f"{path}: non-final line {i} has {len(revs)} revisions, expected 500")
            expect_first = cont["rvcontinue"].split("|")[0]
    if first is None or ts_key(first) < "20010101000000":
        sys.exit(f"{path}: first timestamp {first} before 2001-01-01")
    lo = int(common.COUNT_LOWER_RATIO * value)
    hi = value + common.COUNT_UPPER_SLACK
    status = "ok" if lo <= count <= hi else "count_outside_tolerance"
    if count < common.MIN_VALUES_PER_PAGE:
        sys.exit(f"{path}: only {count} revisions (< {common.MIN_VALUES_PER_PAGE})")
    print(json.dumps({
        "rank": rank, "pageid": pageid, "title": title, "responses": len(lines),
        "revisions_with_timestamp": count, "revisions_without_timestamp": hidden,
        "mostrevisions_value": value, "count_status": status,
        "first_timestamp": first, "last_timestamp": last,
        "bytes": os.path.getsize(path),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
