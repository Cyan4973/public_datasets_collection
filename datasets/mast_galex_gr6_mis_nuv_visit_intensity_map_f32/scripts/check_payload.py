#!/usr/bin/env python3
"""Semantic payload checks run by download.sh.

  check_payload.py gz <file> <sources.tsv> <name>   -> prints sha256 of the .gz on success
  check_payload.py evidence <html>                  -> MAST data-use page still states CC0
"""
import hashlib
import html
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import galex_fits as gf  # noqa: E402


def fail(msg):
    print(f"FATAL {msg}", file=sys.stderr)
    sys.exit(2)


def cmd_gz(path, sources, name):
    rows = [r for r in gf.read_sources(sources) if r["name"] == name]
    if len(rows) != 1:
        fail(f"{name} not pinned exactly once in sources.tsv")
    row = rows[0]
    size = os.path.getsize(path)
    if size != int(row["object_size"]):
        fail(f"{name} size {size} != pinned {row['object_size']}")
    try:
        buf = gf.load_gz(path)  # full gunzip, CRC32 + ISIZE checked by gzip module
    except (OSError, EOFError) as exc:
        fail(f"{name} is not a complete gzip stream: {exc}")
    try:
        h, hb, raw = gf.parse_header(buf)
        gf.check_regime(h, row["tile"])
    except (ValueError, KeyError, UnicodeDecodeError) as exc:
        fail(f"{name} header regime: {exc}")
    if hb != int(row["header_bytes"]) or hashlib.sha256(raw).hexdigest() != row["header_sha256"]:
        fail(f"{name} header bytes/SHA-256 differ from discovery pin")
    if len(buf) < hb + gf.DATA_BYTES:
        fail(f"{name} decompressed length {len(buf)} < header + 3840x3840x4")
    data = gf.decode_le(buf, hb)
    import array
    a = array.array("f")
    a.frombytes(data)
    zeros = a.count(0.0)
    if zeros == len(a) or zeros / len(a) > 0.80:
        fail(f"{name} zero fraction {zeros / len(a):.3f} > 0.80")
    print(hashlib.sha256(open(path, "rb").read()).hexdigest())


def cmd_evidence(path):
    text = open(path, encoding="utf-8", errors="replace").read()
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)))
    if not re.search(r"licensed under CC0", text):
        fail("MAST data-use page no longer states 'licensed under CC0'")
    print("evidence_ok mast_data_use CC0 sentence present")


if __name__ == "__main__":
    if sys.argv[1] == "gz":
        cmd_gz(*sys.argv[2:5])
    elif sys.argv[1] == "evidence":
        cmd_evidence(sys.argv[2])
    else:
        fail(f"unknown command {sys.argv[1]}")
