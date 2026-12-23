#!/usr/bin/env python3
"""Discovery helper for discover.sh (one-time; output pinned in pages.tsv).

select <scratch>: read querypage_*.json, print rank<TAB>value<TAB>title for
                  every 2nd entry (ranks 1, 3, ..., 4999).
pin <scratch>:    join selected.tsv with batch_*.info.json, drop missing /
                  redirect / non-ns-0 entries, print the pinned TSV.
"""
import glob
import json
import os
import sys

STRIDE = 2
EXPECTED_CACHED = "2026-12-11T01:33:19Z"


def select(scratch):
    entries = []
    cached = set()
    for off in range(0, 5000, 500):
        with open(os.path.join(scratch, f"querypage_{off}.json"), encoding="utf-8") as f:
            d = json.load(f)
        if "error" in d:
            sys.exit(f"API error at offset {off}: {d['error']}")
        q = d["query"]["querypage"]
        if q["name"] != "Mostrevisions":
            sys.exit("unexpected querypage name")
        cached.add(q["cachedtimestamp"])
        entries.extend(q["results"])
    if len(cached) != 1:
        sys.exit(f"querypage cache changed during discovery: {cached}")
    print(f"cachedtimestamp={cached.pop()} entries={len(entries)}", file=sys.stderr)
    if len(entries) != 5000:
        sys.exit(f"expected 5000 entries, got {len(entries)}")
    for i, e in enumerate(entries):
        rank = i + 1
        if i % STRIDE:
            continue
        if e["ns"] != 0:
            print(f"skip rank {rank}: ns {e['ns']}", file=sys.stderr)
            continue
        if "\t" in e["title"] or "|" in e["title"]:
            sys.exit(f"unexpected character in title {e['title']!r}")
        print(f"{rank}\t{int(e['value'])}\t{e['title']}")


def pin(scratch):
    sel = []
    with open(os.path.join(scratch, "selected.tsv"), encoding="utf-8") as f:
        for line in f:
            rank, value, title = line.rstrip("\n").split("\t")
            sel.append((int(rank), int(value), title))
    info = {}
    for path in sorted(glob.glob(os.path.join(scratch, "batch_[0-9][0-9][0-9].info.json"))):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if "error" in d:
            sys.exit(f"API error in {path}: {d['error']}")
        norm = {n["from"]: n["to"] for n in d["query"].get("normalized", [])}
        for p in d["query"]["pages"]:
            info[p["title"]] = p
        for a, b in norm.items():
            if b in info:
                info[a] = info[b]
    print("rank\tpageid\tmostrevisions_value\ttitle")
    seen = set()
    for rank, value, title in sel:
        p = info.get(title)
        if p is None:
            sys.exit(f"title not resolved: {title!r}")
        if p.get("missing") or p.get("invalid"):
            print(f"drop rank {rank} {title!r}: missing/invalid", file=sys.stderr)
            continue
        if p["ns"] != 0:
            print(f"drop rank {rank} {title!r}: ns {p['ns']}", file=sys.stderr)
            continue
        if p.get("redirect"):
            print(f"drop rank {rank} {title!r}: redirect", file=sys.stderr)
            continue
        if p["pageid"] in seen:
            sys.exit(f"duplicate pageid {p['pageid']}")
        seen.add(p["pageid"])
        print(f"{rank}\t{p['pageid']}\t{value}\t{title}")


if __name__ == "__main__":
    {"select": select, "pin": pin}[sys.argv[1]](sys.argv[2])
