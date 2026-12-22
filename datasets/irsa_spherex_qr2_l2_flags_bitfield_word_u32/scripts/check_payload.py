#!/usr/bin/env python3
"""download.sh validator (no network I/O).

  check_payload.py evidence-license <html>   NASA science-data license page must grant CC0
  check_payload.py evidence-irsa <html>      IRSA SPHEREx page must carry the acknowledgement
  check_payload.py headers <file> <sources.tsv> <name>
      PRIMARY+IMAGE header range: size, pinned SHA-256, exposure regime. Exit 0 / 1.
  check_payload.py flags <headers file> <flags file> <sources.tsv> <name>
      FLAGS HDU range: size, pinned header SHA-256, FLAGS header regime and bit-definition
      block, word range, defined bits, per-flag header counts. Prints one tab-separated line
      "<sha256 headers> <sha256 flags> <modal word> <modal share> <zero share>" on stdout.
      Exit 0 = valid and passes the content rule; 3 = valid but fails the content rule
      (modal word share >= 0.80, the file is skipped for the next rank); 1 = invalid (fatal).
"""
from __future__ import annotations

import csv
import hashlib
import html
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spherex_flags as sf  # noqa: E402


def page_text(path: Path) -> str:
    t = path.read_text(encoding="utf-8", errors="replace")
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", t, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)


def fail(msg: str) -> None:
    print(f"FATAL {msg}", file=sys.stderr)
    raise SystemExit(1)


def load_row(sources: Path, name: str) -> dict:
    with sources.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            if row["name"] == name:
                return row
    fail(f"{name} not pinned in {sources}")
    return {}


def check_headers(path: Path, row: dict) -> dict:
    name = row["name"]
    buf = path.read_bytes()
    if len(buf) != int(row["image_data_offset"]):
        fail(f"{name}: header range has {len(buf)} bytes, expected {row['image_data_offset']}")
    if sf.sha256_bytes(buf) != row["headers_sha256"]:
        fail(f"{name}: PRIMARY+IMAGE header bytes differ from the pinned SHA-256")
    try:
        info = sf.walk_headers(buf)
    except (sf.FitsError, UnicodeDecodeError) as exc:
        fail(f"{name}: header walk failed: {exc}")
    if info["image_data_offset"] != len(buf) or info["flags_hdr_offset"] != int(row["flags_hdr_offset"]):
        fail(f"{name}: offsets differ from the pins")
    bad = sf.check_exposure(info, name)
    if bad:
        fail(f"{name}: exposure regime violations {bad}")
    if info["image"].get("OBSID") != row["obsid"] or str(info["image"].get("EXPIDN")) != row["expidn"]:
        fail(f"{name}: OBSID/EXPIDN differ from pin")
    return info


def main() -> None:
    mode = sys.argv[1]
    if mode == "evidence-license":
        t = page_text(Path(sys.argv[2]))
        need = ["data that is provided from a NASA-led mission", "licensed as Creative Commons Zero",
                "There are no restrictions on the usage of these data"]
        missing = [s for s in need if s not in t]
        if missing:
            fail(f"license page no longer carries {missing}")
        print("license_evidence_ok CC0 sentence present")
        return
    if mode == "evidence-irsa":
        t = page_text(Path(sys.argv[2]))
        need = ["SPHEREx", "This publication makes use of data products from the Spectro-Photometer",
                "funded by the National Aeronautics and Space Administration"]
        missing = [s for s in need if s not in t]
        if missing:
            fail(f"IRSA SPHEREx page no longer carries {missing}")
        print("irsa_evidence_ok acknowledgement present")
        return
    if mode == "headers":
        row = load_row(Path(sys.argv[3]), sys.argv[4])
        check_headers(Path(sys.argv[2]), row)
        print(hashlib.sha256(Path(sys.argv[2]).read_bytes()).hexdigest())
        return
    if mode != "flags":
        fail(f"unknown mode {mode}")
    hpath, fpath, sources, name = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), sys.argv[5]
    row = load_row(sources, name)
    info = check_headers(hpath, row)
    buf = fpath.read_bytes()
    hlen = int(row["flags_hdr_len"])
    if len(buf) != int(row["flags_hdu_bytes"]) or len(buf) != hlen + sf.DATA_BYTES:
        fail(f"{name}: FLAGS range has {len(buf)} bytes, expected {row['flags_hdu_bytes']}")
    if sf.sha256_bytes(buf[:hlen]) != row["flags_header_sha256"]:
        fail(f"{name}: FLAGS header bytes differ from the pinned SHA-256")
    try:
        fl = sf.walk_flags(buf)
    except (sf.FitsError, UnicodeDecodeError) as exc:
        fail(f"{name}: FLAGS header walk failed: {exc}")
    if fl["header_len"] != hlen:
        fail(f"{name}: FLAGS header length {fl['header_len']} differs from pin {hlen}")
    bad = sf.check_flags_header(fl, info["image"])
    if bad:
        fail(f"{name}: FLAGS header regime violations {bad}")
    try:
        words = sf.decode_be_i32(buf[hlen:])
    except sf.FitsError as exc:
        fail(f"{name}: {exc}")
    st = sf.word_stats(words)
    probs = sf.semantic_problems(st, fl["cards"])
    if probs:
        fail(f"{name}: semantically invalid FLAGS data {probs}")
    print(f"{name} distinct={st['distinct_words']} max={st['max_word']:#x} modal={st['modal_word']:#x} "
          f"modal_share={st['modal_share']:.4f} zero_share={st['zero_share']:.4f} "
          f"source={st['bit_counts']['SOURCE'] / st['value_count']:.4f}", file=sys.stderr)
    print("\t".join([hashlib.sha256(hpath.read_bytes()).hexdigest(), hashlib.sha256(buf).hexdigest(),
                     str(st["modal_word"]), f"{st['modal_share']:.6f}", f"{st['zero_share']:.6f}"]))
    if not sf.content_rule_ok(st):
        raise SystemExit(3)


if __name__ == "__main__":
    main()
