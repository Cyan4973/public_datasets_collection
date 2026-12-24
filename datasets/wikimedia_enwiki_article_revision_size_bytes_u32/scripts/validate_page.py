#!/usr/bin/env python3
"""Validate one complete page-history file (one API response per line).

Usage: validate_page.py inventory <histories_dir> <pages.tsv>
  Validates every pinned <pageid>.jsonl and prints one JSON summary line per
  page (download.sh writes them to page_inventory.jsonl).

check_file() is also imported by fetch_round.py before a .part is renamed.
It checks the whole continuation chain (every non-final line holds exactly
500 revisions and carries an rvcontinue whose timestamp equals the first
timestamp of the next line; the last line is batchcomplete without
continue), that timestamps are non-decreasing and inside [2001-01-01,
cutoff], that sizes are integers in [0, 16 MiB], and that at least 1,000
revisions carry a size. Exits non-zero (SystemExit) on any violation.
"""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def check_file(path, pageid):
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    if lines[-1] != "":
        raise SystemExit(f"{path}: missing final newline (truncated file)")
    lines = lines[:-1]
    if not lines:
        raise SystemExit(f"{path}: empty")
    sizes = 0
    no_size = 0
    no_ts = 0
    prev = None
    expect_first = None
    first = last = None
    title = None
    for i, line in enumerate(lines):
        d = json.loads(line)
        if "error" in d or "warnings" in d:
            raise SystemExit(f"{path}: line {i} carries error/warnings")
        (p,) = d["query"]["pages"]
        if p.get("pageid") != pageid or p.get("ns") != 0 or p.get("missing") or p.get("invalid"):
            raise SystemExit(f"{path}: line {i} bad page block")
        title = p.get("title")
        revs = p["revisions"]
        if expect_first is not None and "timestamp" in revs[0] \
                and common.ts_key(revs[0]["timestamp"]) != expect_first:
            raise SystemExit(f"{path}: line {i} first timestamp {revs[0]['timestamp']} != rvcontinue {expect_first}")
        for r in revs:
            sz = r.get("size")
            if sz is None:
                no_size += 1
            elif type(sz) is not int or not 0 <= sz <= common.MAX_SIZE_BYTES:
                raise SystemExit(f"{path}: implausible size {sz!r} at line {i}")
            else:
                sizes += 1
            ts = r.get("timestamp")
            if ts is None:
                no_ts += 1
                continue
            k = common.ts_key(ts)
            if prev is not None and k < prev:
                raise SystemExit(f"{path}: timestamps decrease at line {i}: {ts}")
            if k > common.CUTOFF_KEY:
                raise SystemExit(f"{path}: timestamp {ts} after cutoff")
            if first is None:
                first = ts
            last = ts
            prev = k
        is_last = i == len(lines) - 1
        cont = d.get("continue")
        if is_last:
            if cont is not None or d.get("batchcomplete") is not True:
                raise SystemExit(f"{path}: chain truncated (last line still continues)")
        else:
            if cont is None or "rvcontinue" not in cont:
                raise SystemExit(f"{path}: chain broken at line {i} (no rvcontinue)")
            if len(revs) != common.RVLIMIT:
                raise SystemExit(f"{path}: non-final line {i} has {len(revs)} revisions, expected {common.RVLIMIT}")
            expect_first = cont["rvcontinue"].split("|")[0]
    if first is None or common.ts_key(first) < common.MIN_TS_KEY:
        raise SystemExit(f"{path}: first timestamp {first} before 2001-01-01")
    if sizes < common.MIN_VALUES_PER_PAGE:
        raise SystemExit(f"{path}: only {sizes} revisions with a size (< {common.MIN_VALUES_PER_PAGE})")
    return {"pageid": pageid, "title": title, "responses": len(lines),
            "revisions_with_size": sizes, "revisions_without_size": no_size,
            "revisions_without_timestamp": no_ts, "first_timestamp": first,
            "last_timestamp": last, "bytes": os.path.getsize(path)}


def inventory(hist_dir, pages_tsv):
    for rank, pageid, value, title in sorted(common.read_pages(pages_tsv)):
        s = check_file(os.path.join(hist_dir, f"{pageid}.jsonl"), pageid)
        n = s["revisions_with_size"] + s["revisions_without_size"]
        lo = int(common.COUNT_LOWER_RATIO * value)
        hi = value + common.COUNT_UPPER_SLACK
        row = {"rank": rank, "mostrevisions_value": value,
               "count_status": "ok" if lo <= n <= hi else "count_outside_tolerance"}
        row.update(s)
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    if sys.argv[1] != "inventory":
        sys.exit("usage: validate_page.py inventory <histories_dir> <pages.tsv>")
    inventory(sys.argv[2], sys.argv[3])
