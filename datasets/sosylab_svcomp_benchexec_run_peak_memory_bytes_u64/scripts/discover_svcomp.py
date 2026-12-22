#!/usr/bin/env python3
"""Resolve the SV-COMP verification result files from saved index pages.

Usage: discover_svcomp.py <out.tsv> <year>=<results-verified/index.html> ...

The yearly results-verified/index.html pages link every run-set result file
only through its HTML table ('<file>.table.html'); stripping '.table.html'
gives the bz2 result XML in the same directory. This script lists the linked
result files in first-occurrence (published table) order and classifies each:

  kept                      a ranked verification category
  excluded_demo_rundef      run definition name ends with '_demo'
                            (2026 C.Huawei-Concurrency-Challenges (Demo))
  excluded_demo_svlib       task set starts with 'SV-LIB.'
                            (2026 'SV-LIB Verification (Demo)')
  excluded_demo_marked      link followed by '<sup>Demo</sup>' in the table
                            (2025 RuntimeException-Java demo category)

Output TSV columns: year, seq, status, tool, timestamp, rundef, taskset, name.
Only parses local files; no network.
"""
import re
import sys

NAME_RE = re.compile(
    r"^(?P<tool>.+?)\.(?P<ts>\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.results\."
    r"(?P<rundef>[^.]+)\.(?P<taskset>.+?)\.xml\.bz2(?:\.(?:fixed|merged)\.xml\.bz2)?$"
)
LINK_RE = re.compile(
    r"""href=["']([^"'<>]+?\.xml\.bz2[^"'<>]*?)\.table\.html["']\s*>([^<]*)</a>\s*(<sup>Demo</sup>)?"""
)


def parse_name(name):
    m = NAME_RE.match(name)
    if not m:
        raise SystemExit(f"FATAL: unparseable result file name {name!r}")
    return m.groupdict()


def discover(year, html):
    order = []
    marked = set()
    for m in LINK_RE.finditer(html):
        name = m.group(1)
        if "/" in name:
            raise SystemExit(f"FATAL: {year}: link outside results-verified/: {name!r}")
        if name not in order:
            order.append(name)
        if m.group(3):
            marked.add(name)
    rows = []
    yy = str(year)[2:]
    for seq, name in enumerate(order):
        d = parse_name(name)
        if not d["rundef"].startswith(f"SV-COMP{yy}_"):
            raise SystemExit(f"FATAL: {year}: run definition {d['rundef']!r} is not SV-COMP{yy}_*")
        if d["rundef"].endswith("_demo"):
            status = "excluded_demo_rundef"
        elif d["taskset"].startswith("SV-LIB."):
            status = "excluded_demo_svlib"
        elif name in marked:
            status = "excluded_demo_marked"
        else:
            status = "kept"
        rows.append((str(year), str(seq), status, d["tool"], d["ts"], d["rundef"], d["taskset"], name))
    return rows


def main():
    out = sys.argv[1]
    rows = []
    for arg in sys.argv[2:]:
        year, path = arg.split("=", 1)
        with open(path, encoding="utf-8", errors="replace") as fh:
            html = fh.read()
        yr = discover(int(year), html)
        if not yr:
            raise SystemExit(f"FATAL: {year}: no result-file links found in {path}")
        rows.extend(yr)
        counts = {}
        for r in yr:
            counts[r[2]] = counts.get(r[2], 0) + 1
        print(f"discover year={year} linked={len(yr)} " + " ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("year\tseq\tstatus\ttool\ttimestamp\trundef\ttaskset\tname\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")


if __name__ == "__main__":
    main()
