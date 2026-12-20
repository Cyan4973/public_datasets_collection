#!/usr/bin/env python3
"""Validate pinned sources: S3 HEAD headers and the per-cell metadata.xml.

  head      --headers hdr.txt --size N --etag E
      the final header block of a HEAD response must be HTTP 200 with the
      pinned Content-Length and ETag.
  metadata  --xml cell.metadata.xml --size N --sha256 H
      the SMRT-cell metadata.xml must match its pinned size and sha256 and
      describe an HG002 sample run with DNA/Polymerase Binding Kit P6
      (100356300), sequencing kit 100356200 (C4), primary-analysis config
      2-3-0_P6-C4.xml and instrument software 2.3.0.0.140640.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import xml.etree.ElementTree as ET

NS = "{http://pacificbiosciences.com/PAP/Metadata.xsd}"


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


def cmd_metadata(a):
    raw = open(a.xml, "rb").read()
    if len(raw) != a.size or hashlib.sha256(raw).hexdigest() != a.sha256:
        raise SystemExit(f"metadata.xml size/sha256 drift ({len(raw)} bytes)")
    root = ET.fromstring(raw.decode("utf-8-sig"))

    def t(path):
        return (root.findtext("/".join(NS + p for p in path.split("/"))) or "").strip()

    checks = {
        "Sample/Name": lambda v: "HG002" in v.upper(),
        "BindingKit/Name": lambda v: v == "DNA/Polymerase Binding Kit P6",
        "BindingKit/PartNumber": lambda v: v == "100356300",
        "SequencingKit/PartNumber": lambda v: v == "100356200",
        "Primary/ConfigFileName": lambda v: v == "2-3-0_P6-C4.xml",
        "InstCtrlVer": lambda v: v == "2.3.0.0.140640",
    }
    got = {k: t(k) for k in checks}
    bad = {k: v for k, v in got.items() if not checks[k](v)}
    if bad:
        raise SystemExit(f"metadata.xml fails P6-C4/HG002 checks: {bad}")
    for other in ("HG003", "HG004"):
        if other in got["Sample/Name"].upper():
            raise SystemExit(f"metadata.xml sample {got['Sample/Name']!r} is not HG002")
    print(f"metadata ok sample={got['Sample/Name']} binding={got['BindingKit/Name']} config={got['Primary/ConfigFileName']}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("head")
    h.add_argument("--headers", required=True)
    h.add_argument("--size", type=int, required=True)
    h.add_argument("--etag", required=True)
    m = sub.add_parser("metadata")
    m.add_argument("--xml", required=True)
    m.add_argument("--size", type=int, required=True)
    m.add_argument("--sha256", required=True)
    a = ap.parse_args()
    return cmd_head(a) if a.cmd == "head" else cmd_metadata(a)


if __name__ == "__main__":
    sys.exit(main())
