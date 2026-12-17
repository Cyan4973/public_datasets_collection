#!/usr/bin/env python3
"""Independent verification for fermi_gbm_daily_cspec_nai_channel_counts_u16.

Separate implementation from gbm_cspec.py: its own FITS card scanner (keyword
search per 80-byte card, no shared code), its own SPECTRUM column-offset
computation, and arithmetic conversion (struct '>128h' + 32768 -> '<128H')
instead of the builder's XOR. Checks byte equality of every sample with the
source COUNTS column, every index statistic, the sample inventory, manifest
totals and the degeneracy rules (min < max, >= 64 distinct values, < 80% of
one value).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "fermi_gbm_daily_cspec_nai_channel_counts_u16"
SERIES_ID = "gbm_cspec_n0_channel_counts_u16"
CH = 128
SIZES = {"I": 2, "E": 4, "D": 8, "J": 4, "K": 8, "B": 1, "L": 1, "A": 1}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def hdus(buf: bytes):
    """Yield (cards, data_offset, data_len) for each HDU, independent scanner."""
    pos = 0
    while pos < len(buf):
        cards = {}
        while True:
            card = buf[pos:pos + 80].decode("ascii")
            if len(card) < 80:
                fail("header runs past end of file")
            pos += 80
            if card.startswith("END") and card[3:].strip() == "":
                break
            if "=" in card[8:10]:
                text = card[10:]
                if text.lstrip().startswith("'"):
                    s = text.lstrip()[1:]
                    cards[card[:8].strip()] = s[:s.index("'")].strip()
                else:
                    cards[card[:8].strip()] = text.split("/")[0].strip()
        pos = -(-pos // 2880) * 2880
        n = 0
        if int(cards["NAXIS"]) > 0:
            n = abs(int(cards["BITPIX"])) // 8
            for i in range(int(cards["NAXIS"])):
                n *= int(cards[f"NAXIS{i + 1}"])
            n += int(cards.get("PCOUNT", "0"))
        yield cards, pos, n
        pos += -(-n // 2880) * 2880
    if pos != len(buf):
        fail("HDU walk does not end at end of file")


def decode(buf: bytes, name: str) -> tuple[bytes, int]:
    found = list(hdus(buf))
    if found[0][0].get("DETNAM") != "NAI_00" or found[0][0].get("DATATYPE") != "CSPEC" \
            or found[0][0].get("FILENAME") != name:
        fail(f"{name}: primary identity")
    spec = [h for h in found if h[0].get("EXTNAME") == "SPECTRUM"]
    if len(spec) != 1 or found.index(spec[0]) != 2:
        fail(f"{name}: SPECTRUM must be the third HDU")
    cards, off, nbytes = spec[0]
    if cards.get("DETCHANS") != "128" or cards.get("NAXIS1") != "278" or cards.get("TZERO1") != "32768":
        fail(f"{name}: SPECTRUM schema")
    width = int(cards["NAXIS1"])
    rows = int(cards["NAXIS2"])
    col = None
    cursor = 0
    for i in range(1, int(cards["TFIELDS"]) + 1):
        form = cards[f"TFORM{i}"]
        rep = int(form[:-1] or "1")
        if cards[f"TTYPE{i}"] == "COUNTS":
            if form != "128I":
                fail(f"{name}: COUNTS TFORM {form}")
            col = cursor
        cursor += rep * SIZES[form[-1]]
    if col is None or cursor != width:
        fail(f"{name}: COUNTS column/row width")
    out = bytearray()
    unpack = struct.Struct(">128h").unpack_from
    pack = struct.Struct("<128H").pack
    for r in range(rows):
        out += pack(*[v + 32768 for v in unpack(buf, off + r * width + col)])
    return bytes(out), rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--samples-dir", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--stats", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest primary series missing")
    with args.sources.open(encoding="utf-8", newline="") as handle:
        sources = list(csv.DictReader(handle, delimiter="\t"))
    index = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(sources):
        fail(f"index has {len(index)} entries, sources {len(sources)}")
    by_file = {e["source_file"]: e for e in index}
    total_bytes = 0
    total_values = 0
    for src in sources:
        name = Path(src["key"]).name
        entry = by_file.get(name)
        if entry is None:
            fail(f"no index entry for {name}")
        buf = (args.download_dir / name).read_bytes()
        if len(buf) != int(src["bytes"]) or hashlib.md5(buf).hexdigest() != src["s3_etag"]:
            fail(f"{name}: source size/MD5 differs from pin")
        expected, rows = decode(buf, name)
        if rows != int(src["rows"]):
            fail(f"{name}: rows {rows} != pinned {src['rows']}")
        sample = args.data_root / entry["sample_path"]
        got = sample.read_bytes()
        if got != expected:
            fail(f"{name}: sample bytes differ from independent decode")
        values = struct.unpack(f"<{len(got) // 2}H", got)
        hist = Counter(values)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(got), "value_count": len(values),
            "sample_shape": [rows, CH], "minimum": min(values), "maximum": max(values),
            "distinct_values": len(hist), "zero_count": hist.get(0, 0),
            "sha256": hashlib.sha256(got).hexdigest(), "date": src["date"],
        }
        for key, value in checks.items():
            if entry.get(key) != value:
                fail(f"{name}: index {key}={entry.get(key)!r} != {value!r}")
        if not str(entry["sample_path"]).startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            fail(f"{name}: sample_path layout")
        if min(values) == max(values) or len(hist) < 64:
            fail(f"{name}: degenerate sample")
        if hist.most_common(1)[0][1] / len(values) >= 0.8:
            fail(f"{name}: one value >= 80%")
        total_bytes += len(got)
        total_values += len(values)
    on_disk = sorted(p.name for p in args.samples_dir.glob("*.bin"))
    if on_disk != sorted(Path(e["sample_path"]).name for e in index):
        fail("sample directory inventory differs from index")
    if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")
    stats = json.loads(args.stats.read_text(encoding="utf-8"))
    if stats["values"] != total_values or stats["bytes"] != total_bytes or stats["samples"] != len(index):
        fail("ingest_stats totals differ")
    print(f"verify ok samples={len(index)} values={total_values} bytes={total_bytes}")


if __name__ == "__main__":
    main()
