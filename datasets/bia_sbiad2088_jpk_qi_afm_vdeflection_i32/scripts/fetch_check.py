#!/usr/bin/env python3
"""Validation helpers for download.sh (no network I/O here; curl does that).

usage:
  fetch_check.py study STUDY_JSON
  fetch_check.py range HEADERS_FILE START END TOTAL ETAG
"""
from __future__ import annotations

import json
import re
import sys


def check_study(path: str) -> None:
    doc = json.load(open(path, encoding="utf-8"))
    if doc.get("accno") != "S-BIAD2088":
        raise SystemExit(f"FATAL: study accno {doc.get('accno')!r}")
    top = {a.get("name"): a for a in doc.get("attributes", [])}
    if top.get("DOI", {}).get("value") != "10.6019/S-BIAD2088":
        raise SystemExit("FATAL: study DOI mismatch")
    section = doc.get("section", {})
    attrs = {a.get("name"): a for a in section.get("attributes", [])}
    lic = attrs.get("License", {})
    if lic.get("value") != "CC BY 4.0":
        raise SystemExit(f"FATAL: license {lic.get('value')!r} is not 'CC BY 4.0'")
    text = json.dumps(doc)
    for needle in ("Atomic force microscope (AFM) of live E. coli", "Quantitative Imaging (QI) mode"):
        if needle not in text:
            raise SystemExit(f"FATAL: study JSON lacks {needle!r}")
    urls = [q.get("value") for q in lic.get("valqual", []) if q.get("name") == "URL"]
    print(f"study ok: S-BIAD2088 license={lic.get('value')} url={urls}")


def check_range(headers: str, start: int, end: int, total: int, etag: str) -> None:
    text = open(headers, encoding="latin-1").read().replace("\r\n", "\n")
    final = [b for b in text.split("\n\n") if b.strip()][-1]
    lines = final.strip("\n").split("\n")
    if not re.match(r"HTTP/\S+ 206", lines[0]):
        raise SystemExit(f"FATAL: expected HTTP 206, got {lines[0]!r}")
    fields = {}
    for line in lines[1:]:
        k, _, v = line.partition(":")
        fields[k.strip().lower()] = v.strip()
    want = f"bytes {start}-{end}/{total}"
    if fields.get("content-range") != want:
        raise SystemExit(f"FATAL: Content-Range {fields.get('content-range')!r} != {want!r}")
    if fields.get("etag", "").strip('"') != etag.strip('"'):
        raise SystemExit(f"FATAL: ETag {fields.get('etag')!r} != pinned {etag!r} (upstream file changed)")


def main() -> None:
    if sys.argv[1] == "study":
        check_study(sys.argv[2])
    elif sys.argv[1] == "range":
        check_range(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]), sys.argv[6])
    else:
        raise SystemExit("unknown mode")


if __name__ == "__main__":
    main()
