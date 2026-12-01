#!/usr/bin/env python3
"""Assemble scripts/members.tsv from probe files fetched by discover.sh.

Input directory layout (written by discover.sh):
  <probe>/sizes.tsv              quarter <TAB> zip_size
  <probe>/<quarter>.tail         last 256 KiB of the quarterly zip
  <probe>/<quarter>__<date>.lfh  first 1 KiB of the member's local file header

Usage:
  discover.py select --probe DIR --first YYYY-MM --last YYYY-MM   -> quarter<TAB>date<TAB>offset per member
  discover.py emit   --probe DIR --first YYYY-MM --last YYYY-MM --out members.tsv
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bbzip  # noqa: E402

BASE = "https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data"
DAY1 = re.compile(r"^(?:[^/]*/)?(\d{4})-(\d{2})-01\.csv$")
COLS = ["member", "quarter", "zip_url", "zip_size", "zip_member", "method", "crc", "csize",
        "usize", "offset", "header_len", "range_start", "range_end", "range_len"]


def quarters(first, last):
    fy, fm = map(int, first.split("-"))
    ly, lm = map(int, last.split("-"))
    out = []
    y, m = fy, fm
    while (y, m) <= (ly, lm):
        q = f"Q{(m - 1) // 3 + 1}_{y}"
        if q not in out:
            out.append(q)
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def selected(probe, first, last):
    sizes = {}
    with open(os.path.join(probe, "sizes.tsv")) as fh:
        for line in fh:
            q, s = line.split()
            sizes[q] = int(s)
    rows = []
    for q in quarters(first, last):
        tail = open(os.path.join(probe, f"{q}.tail"), "rb").read()
        ents, _o, _s, _z = bbzip.parse_tail(tail, sizes[q])
        seen = set()
        for e in ents:
            if e["name"].startswith("__MACOSX/") or "/._" in e["name"]:
                continue
            m = DAY1.match(e["name"])
            if not m:
                continue
            ym = f"{m.group(1)}-{m.group(2)}"
            if not (first <= ym <= last):
                continue
            date = f"{ym}-01"
            if date in seen:
                raise SystemExit(f"duplicate member for {date} in {q}")
            seen.add(date)
            rows.append((q, date, sizes[q], e))
    rows.sort(key=lambda r: r[1])
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["select", "emit"])
    ap.add_argument("--probe", required=True)
    ap.add_argument("--first", required=True)
    ap.add_argument("--last", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    rows = selected(a.probe, a.first, a.last)
    if a.cmd == "select":
        for q, date, _size, e in rows:
            print(f"{q}\t{date}\t{e['offset']}")
        return
    out = ["\t".join(COLS)]
    for q, date, size, e in rows:
        head = open(os.path.join(a.probe, f"{q}__{date}.lfh"), "rb").read()
        name, hlen, method, _flags, *_ = bbzip.parse_local(head)
        if name != e["name"] or method != e["method"]:
            raise SystemExit(f"local header mismatch for {q} {date}")
        if e["method"] != 8:
            raise SystemExit(f"unexpected method {e['method']} for {date}")
        start = e["offset"]
        end = start + hlen + e["csize"] - 1
        out.append("\t".join(str(x) for x in (
            date, q, f"{BASE}/data_{q}.zip", size, e["name"], e["method"], f"{e['crc']:08x}",
            e["csize"], e["usize"], e["offset"], hlen, start, end, end - start + 1)))
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    total = sum(int(l.split("\t")[13]) for l in out[1:])
    print(f"members={len(out) - 1} range_bytes={total}")


if __name__ == "__main__":
    main()
