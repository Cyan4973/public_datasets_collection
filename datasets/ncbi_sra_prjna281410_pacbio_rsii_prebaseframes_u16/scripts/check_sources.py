#!/usr/bin/env python3
"""Validate pinned sources against NCBI efetch metadata and S3 HEAD headers.

  efetch  --xml efetch.xml --sources sources.tsv
      every pinned run must appear as a RUN element of experiment SRX997815
      (250 bp library, PacBio RS II, E. coli O104:H4 C227-11) listing the
      pinned p0.1 bax.h5 file with the same size, md5 and anonymous S3 URL.
  head    --headers hdr.txt --size N --etag E
      the final header block of a HEAD response must be HTTP 200 with the
      pinned Content-Length and ETag.
"""
from __future__ import annotations

import argparse
import csv
import sys
import xml.etree.ElementTree as ET


def cmd_efetch(a):
    root = ET.parse(a.xml).getroot()
    with open(a.sources, newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    runs = {}
    for pkg in root.findall("EXPERIMENT_PACKAGE"):
        exp = pkg.find("EXPERIMENT")
        meta = (
            exp.get("accession"),
            exp.findtext(".//LIBRARY_NAME"),
            exp.findtext(".//INSTRUMENT_MODEL"),
            exp.findtext("TITLE") or "",
        )
        for run in pkg.iter("RUN"):
            runs.setdefault(run.get("accession"), (meta, run))
    for src in sources:
        acc = src["run_accession"]
        if acc not in runs:
            raise SystemExit(f"{acc}: not present in efetch XML")
        (exp_acc, lib, inst, title), run = runs[acc]
        if exp_acc != src["experiment_accession"] or lib != "250 bp" or inst != "PacBio RS II" \
                or "C227-11" not in title:
            raise SystemExit(f"{acc}: experiment metadata drift {exp_acc!r} {lib!r} {inst!r} {title!r}")
        hit = None
        for sf in run.iter("SRAFile"):
            if sf.get("filename") == src["file_name"]:
                urls = [x.get("url") for x in sf.findall("Alternatives") if x.get("access_type") == "anonymous"]
                if src["url"] in urls:
                    hit = sf
        if hit is None:
            raise SystemExit(f"{acc}: efetch does not list {src['file_name']} at {src['url']} anonymously")
        if hit.get("size") != src["size_bytes"] or (hit.get("md5") or "").lower() != src["sra_md5"]:
            raise SystemExit(f"{acc}: size/md5 drift {hit.get('size')} {hit.get('md5')}")
    print(f"efetch ok: {len(sources)} runs map to their pinned p0.1 bax.h5 parts")
    return 0


def cmd_head(a):
    text = open(a.headers, encoding="latin-1").read().replace("\r", "")
    blocks = [b for b in text.split("\n\n") if b.strip()]
    last = blocks[-1].splitlines()
    status = last[0].split()
    hdr = {}
    for line in last[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    if len(status) < 2 or status[1] != "200":
        raise SystemExit(f"HEAD status {last[0]!r}")
    if hdr.get("content-length") != str(a.size):
        raise SystemExit(f"Content-Length {hdr.get('content-length')} != pinned {a.size}")
    if hdr.get("etag", "").strip('"') != a.etag:
        raise SystemExit(f"ETag {hdr.get('etag')} != pinned {a.etag}")
    print(f"head ok size={a.size} etag={a.etag}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("efetch")
    e.add_argument("--xml", required=True)
    e.add_argument("--sources", required=True)
    h = sub.add_parser("head")
    h.add_argument("--headers", required=True)
    h.add_argument("--size", type=int, required=True)
    h.add_argument("--etag", required=True)
    a = ap.parse_args()
    return cmd_efetch(a) if a.cmd == "efetch" else cmd_head(a)


if __name__ == "__main__":
    sys.exit(main())
