#!/usr/bin/env python3
"""Author-time helper for discover.sh: content-blind frame selection and pinning.

select: parse each record's Apache "input/" listing, keep NNNNNN_01.tif (left
camera), require a gap-free index run, pick positions k*floor(N/16), k=0..15.
pin: merge the HEAD responses (Content-Length, ETag, Last-Modified) into
frames.tsv.
"""
import argparse
import re
import sys
from pathlib import Path

BASE = "https://data-dataref.ifremer.fr/stereo"
LEFT = re.compile(r'href="(\d{6})_01\.tif"')


def cmd_select(args):
    rows = []
    for rec in args.records:
        campaign, record = rec.split("/")
        text = (Path(args.listings) / (rec.replace("/", "_") + ".html")).read_text(encoding="utf-8", errors="replace")
        names = sorted(set(LEFT.findall(text)))
        idx = [int(n) for n in names]
        if not idx or idx != list(range(idx[0], idx[0] + len(idx))):
            sys.exit(f"{rec}: left-frame index run is not contiguous")
        n = len(names)
        step = n // args.per_record
        for k in range(args.per_record):
            frame = names[k * step]
            rows.append([campaign, record, str(n), str(step), str(k), frame,
                         f"{BASE}/{campaign}/{record}/input/{frame}_01.tif"])
        print(f"{rec}: left frames={n} first={names[0]} last={names[-1]} step={step}")
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("campaign\trecord\tn_left\tstep\tk\tframe\turl\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")


def parse_head(path: Path) -> dict:
    status, headers = None, {}
    for line in path.read_text(encoding="latin-1").splitlines():
        if line.startswith("HTTP/"):
            status, headers = line.split()[1], {}
        elif ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    headers["_status"] = status
    return headers


def cmd_pin(args):
    lines = Path(args.selection).read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    out = ["\t".join(head + ["size_bytes", "etag", "last_modified"])]
    for line in lines[1:]:
        rec = dict(zip(head, line.split("\t")))
        h = parse_head(Path(args.heads) / f"{rec['record']}_{rec['frame']}.hdr")
        if h["_status"] != "200" or h.get("content-type") != "image/tiff":
            sys.exit(f"bad HEAD for {rec['url']}: {h}")
        etag = h["etag"].strip('"')
        out.append(line + f"\t{h['content-length']}\t{etag}\t{h['last-modified']}")
    Path(args.out).write_text("\n".join(out) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--listings", required=True)
    s.add_argument("--per-record", type=int, default=16)
    s.add_argument("--out", required=True)
    s.add_argument("records", nargs="+")
    p = sub.add_parser("pin")
    p.add_argument("--selection", required=True)
    p.add_argument("--heads", required=True)
    p.add_argument("--out", required=True)
    args = ap.parse_args()
    {"select": cmd_select, "pin": cmd_pin}[args.cmd](args)


if __name__ == "__main__":
    main()
