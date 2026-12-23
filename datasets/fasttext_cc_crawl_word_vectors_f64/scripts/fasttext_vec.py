#!/usr/bin/env python3
"""Decode leading word-vector rows from a gzip prefix of a fastText cc.<lang>.300.vec.gz.

Subcommands:
  check-prefix  validate a downloaded prefix (exit 0 ok, 2 = needs more bytes, 1 = invalid)
  build         emit one little-endian float64 matrix (rows x 300) per language + index
Pure standard library.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "fasttext_cc_crawl_word_vectors_f64"
SERIES_ID = "cc_word_vectors_f64"
DIMS = 300
ROWS = 2000
MARGIN_ROWS = 50
TOKEN_RE = re.compile(rb"-?[0-9]+\.[0-9]{4}\Z")
HEADER_RE = re.compile(rb"([0-9]+) ([0-9]+)\Z")
CHUNK = 65536


class Incomplete(Exception):
    pass


def load_languages(path: Path) -> list[dict]:
    langs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        lang, length, etag, last_modified, slice_sha = line.split("\t")
        langs.append({
            "lang": lang,
            "content_length": int(length),
            "etag": etag,
            "last_modified": last_modified,
            "probe_slice_sha256": None if slice_sha == "-" else slice_sha,
        })
    return langs


def decode_slice(prefix: bytes, rows: int = ROWS) -> bytes:
    """Return the decompressed bytes up to and including the (rows+1)-th newline."""
    d = zlib.decompressobj(31)
    out = bytearray()
    need = rows + 1
    for off in range(0, len(prefix), CHUNK):
        out += d.decompress(prefix[off:off + CHUNK])
        if out.count(b"\n") >= need:
            break
    if d.eof and d.unused_data:
        raise ValueError("unexpected multi-member gzip stream")
    pos = -1
    for _ in range(need):
        pos = out.find(b"\n", pos + 1)
        if pos < 0:
            raise Incomplete("only %d complete lines decoded" % out.count(b"\n"))
    return bytes(out[: pos + 1])


def parse_slice(text: bytes, rows: int = ROWS) -> dict:
    lines = text.split(b"\n")
    if lines[-1] != b"" or len(lines) != rows + 2:
        raise ValueError("slice line structure mismatch")
    m = HEADER_RE.match(lines[0].rstrip(b" "))
    if not m:
        raise ValueError(f"bad header line {lines[0][:60]!r}")
    vocab, dims = int(m.group(1)), int(m.group(2))
    if dims != DIMS:
        raise ValueError(f"header dims {dims} != {DIMS}")
    if vocab < rows:
        raise ValueError(f"header vocab {vocab} < {rows}")
    values: list[float] = []
    for i, line in enumerate(lines[1: rows + 1], start=1):
        toks = line.rstrip(b" ").split(b" ")
        if len(toks) < DIMS + 1:
            raise ValueError(f"row {i}: only {len(toks)} space-separated tokens")
        word = b" ".join(toks[:-DIMS])
        if not word:
            raise ValueError(f"row {i}: empty word")
        nums = toks[-DIMS:]
        for t in nums:
            if not TOKEN_RE.match(t):
                raise ValueError(f"row {i}: token {t[:20]!r} is not -?d+.dddd")
        values.extend(float(t.decode("ascii", errors="strict")) for t in nums)
    return {"vocab": vocab, "dims": dims, "values": values}


def check_prefix(args) -> int:
    prefix = Path(args.prefix).read_bytes()
    try:
        text = decode_slice(prefix, args.rows)
        # Require 50 more complete lines as a read-ahead margin, so streaming gzip readers
        # (verify.sh) never hit the truncated end of the prefix.
        decode_slice(prefix, args.rows + MARGIN_ROWS)
    except Incomplete as exc:
        print(f"incomplete lang={args.lang} prefix_bytes={len(prefix)} {exc}")
        return 2
    except (zlib.error, ValueError) as exc:
        print(f"invalid lang={args.lang} {exc}", file=sys.stderr)
        return 1
    try:
        parsed = parse_slice(text, args.rows)
    except ValueError as exc:
        print(f"invalid lang={args.lang} {exc}", file=sys.stderr)
        return 1
    sha = hashlib.sha256(text).hexdigest()
    if args.expect_slice_sha256 and args.expect_slice_sha256 != "-" and sha != args.expect_slice_sha256:
        print(f"invalid lang={args.lang} slice sha256 {sha} != pinned {args.expect_slice_sha256}", file=sys.stderr)
        return 1
    vals = parsed["values"]
    distinct = len(set(vals))
    if distinct < 1000:
        print(f"invalid lang={args.lang} degenerate: {distinct} distinct values", file=sys.stderr)
        return 1
    print(json.dumps({
        "lang": args.lang,
        "prefix_bytes": len(prefix),
        "vocab_header": parsed["vocab"],
        "rows": args.rows,
        "slice_bytes": len(text),
        "slice_sha256": sha,
        "distinct_values": distinct,
        "min": min(vals),
        "max": max(vals),
    }, sort_keys=True))
    return 0


def build(args) -> int:
    data_root = Path(args.data_root).resolve()
    langs = load_languages(Path(args.languages))
    dl = Path(args.downloads)
    prefix_manifest = {}
    for line in (dl / "prefix_manifest.jsonl").read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        prefix_manifest[rec["lang"]] = rec
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    total_values = 0
    for entry in langs:
        lang = entry["lang"]
        rec = prefix_manifest.get(lang)
        if rec is None:
            raise SystemExit(f"FATAL: {lang} missing from prefix_manifest.jsonl")
        prefix = (dl / f"cc.{lang}.300.vec.gz.prefix").read_bytes()
        if len(prefix) != rec["prefix_bytes"]:
            raise SystemExit(f"FATAL: {lang} prefix size changed since download")
        text = decode_slice(prefix, ROWS)
        sha = hashlib.sha256(text).hexdigest()
        if sha != rec["slice_sha256"]:
            raise SystemExit(f"FATAL: {lang} slice sha256 differs from download record")
        if entry["probe_slice_sha256"] and sha != entry["probe_slice_sha256"]:
            raise SystemExit(f"FATAL: {lang} slice sha256 differs from authoring pin")
        parsed = parse_slice(text, ROWS)
        vals = parsed["values"]
        if len(vals) != ROWS * DIMS:
            raise SystemExit(f"FATAL: {lang} value count {len(vals)}")
        payload = struct.pack(f"<{len(vals)}d", *vals)
        path = out_dir / f"cc_{lang}.bin"
        path.write_bytes(payload)
        total_values += len(vals)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.resolve().relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "shape": [ROWS, DIMS],
            "language": lang,
            "source_url": f"https://dl.fbaipublicfiles.com/fasttext/vectors-crawl/cc.{lang}.300.vec.gz",
            "source_etag": entry["etag"],
            "source_content_length": entry["content_length"],
            "vocab_header": parsed["vocab"],
            "prefix_bytes": len(prefix),
            "slice_sha256": sha,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "min": min(vals),
            "max": max(vals),
            "distinct_values": len(set(vals)),
        })
        print(f"sample lang={lang} vocab={parsed['vocab']} values={len(vals)} distinct={len(set(vals))} "
              f"min={min(vals)} max={max(vals)}")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    stats = {
        "dataset_id": DATASET_ID,
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_values * 8,
        "rows_per_sample": ROWS,
        "dims": DIMS,
    }
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_summary samples={len(index_rows)} values={total_values} bytes={total_values * 8}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-prefix")
    c.add_argument("--prefix", required=True)
    c.add_argument("--lang", required=True)
    c.add_argument("--rows", type=int, default=ROWS)
    c.add_argument("--expect-slice-sha256", default="-")
    b = sub.add_parser("build")
    for name in ("languages", "downloads", "samples-dir", "index", "stats", "data-root"):
        b.add_argument(f"--{name}", required=True)
    args = ap.parse_args()
    return check_prefix(args) if args.cmd == "check-prefix" else build(args)


if __name__ == "__main__":
    sys.exit(main())
