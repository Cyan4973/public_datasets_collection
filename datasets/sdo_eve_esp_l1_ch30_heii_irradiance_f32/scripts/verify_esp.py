#!/usr/bin/env python3
"""Independent verification of the SDO/EVE ESP CH_30 samples.

Does not import esp_ch30.py.  Re-reads every inventory file, re-parses the
FITS headers with its own card scanner, recomputes the CH_30 byte offset from
the TFORM list, unpacks the column row by row with struct.unpack_from, applies
the same day policy, and byte-compares every emitted sample.  Also checks the
sample index, ingest stats and manifest counts, and rejects constant or
fill-dominated samples.
"""
from __future__ import annotations

import argparse
import datetime
import gzip
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "sdo_eve_esp_l1_ch30_heii_irradiance_f32"
SERIES_ID = "eve_esp_ch30_heii_irradiance_f32"
MAX_MISSING_FRACTION = 0.20
MIN_ROWS = 1000
MIN_DISTINCT_VALID = 100
WIDTH = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16}
CARD_RE = re.compile(r"^([A-Z0-9_-]{1,8})\s*=\s*('(?:[^']|'')*'|[^/]*)")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def header_at(raw: bytes, pos: int) -> tuple[dict, int]:
    cards = {}
    while True:
        chunk = raw[pos:pos + 2880]
        if len(chunk) != 2880:
            fail("truncated header")
        pos += 2880
        for k in range(0, 2880, 80):
            text = chunk[k:k + 80].decode("ascii")
            if text.startswith("END") and text[3:].strip() == "":
                return cards, pos
            m = CARD_RE.match(text)
            if m and text[8] == "=":
                v = m.group(2).strip()
                if v.startswith("'"):
                    v = v[1:-1].replace("''", "'").strip()
                cards[m.group(1)] = v


def decode(path: str, filename: str, date: datetime.date) -> tuple[bytes, int]:
    raw = gzip.decompress(open(path, "rb").read())
    h0, pos = header_at(raw, 0)
    if (h0.get("SIMPLE"), h0.get("NAXIS")) != ("T", "0"):
        fail(f"{filename}: primary HDU not empty")
    h1, data = header_at(raw, pos)
    checks = {"XTENSION": "BINTABLE", "EXTNAME": "ESP_L1", "INSTRUME": "EVE_ESP", "VERSION": "008",
              "NAXIS1": "126", "TTYPE8": "CH_30", "TFORM8": "E", "TUNIT8": "W m^-2",
              "CADENCE": "0.25", "PCOUNT": "0", "FILENAME": filename[:-3]}
    for k, v in checks.items():
        if h1.get(k) != v:
            fail(f"{filename}: {k}={h1.get(k)!r} expected {v!r}")
    widths = []
    for i in range(1, int(h1["TFIELDS"]) + 1):
        m = re.fullmatch(r"(\d*)([A-Z])", h1[f"TFORM{i}"].strip())
        widths.append((int(m.group(1)) if m.group(1) else 1) * WIDTH[m.group(2)])
    if sum(widths) != 126:
        fail(f"{filename}: TFORM widths sum {sum(widths)}")
    ch_off = sum(widths[:7])
    year_off = sum(widths[:22])
    doy_off = sum(widths[:23])
    tai_off = sum(widths[:31])
    n = int(h1["NAXIS2"])
    if len(raw) < data + 126 * n or (len(raw) - data) % 2880:
        fail(f"{filename}: data section size")
    out = bytearray(4 * n)
    prev_tai = -math.inf
    doy = date.timetuple().tm_yday
    for r in range(n):
        base = data + 126 * r
        # big-endian cell -> little-endian by reversing its 4 bytes (bit-exact,
        # also for NaN payloads)
        out[4 * r:4 * r + 4] = raw[base + ch_off:base + ch_off + 4][::-1]
        if r % 997 == 0 or r == n - 1:
            (yy,) = struct.unpack_from(">h", raw, base + year_off)
            (dd,) = struct.unpack_from(">i", raw, base + doy_off)
            if (yy, dd) != (date.year, doy):
                fail(f"{filename}: row {r} YEAR/DOY {yy}/{dd}")
        (t,) = struct.unpack_from(">d", raw, base + tai_off)
        if not t > prev_tai:
            fail(f"{filename}: TAI not increasing at row {r}")
        prev_tai = t
    return bytes(out), n


def classify(le: bytes) -> dict:
    n = len(le) // 4
    fill = nonfinite = 0
    valid = set()
    tally: dict[int, int] = {}
    vmin, vmax = math.inf, -math.inf
    for (w,) in struct.iter_unpack("<I", le):
        tally[w] = tally.get(w, 0) + 1
    for w, c in tally.items():
        if w == 0xBF800000:
            fill += c
        elif (w >> 23) & 0xFF == 0xFF:
            nonfinite += c
        else:
            valid.add(w)
            (v,) = struct.unpack("<f", struct.pack("<I", w))
            vmin, vmax = min(vmin, v), max(vmax, v)
    return {"n": n, "fill": fill, "nonfinite": nonfinite, "distinct": len(valid),
            "missing": (fill + nonfinite) / n, "top": max(tally.values()) / n,
            "min": vmin, "max": vmax}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--min-kept", type=int, default=150)
    a = ap.parse_args()
    root = a.data_root
    lines = open(a.inventory, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    inv = [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l.strip()]
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(index_path, encoding="utf-8")]
    by_date = {row["date"]: row for row in index}
    if len(by_date) != len(index):
        fail("duplicate dates in index")
    expect_kept, expect_drop = [], []
    for f in inv:
        date = datetime.date.fromisoformat(f["date"])
        path = os.path.join(root, "downloads", DATASET_ID, "daily", f["filename"])
        if os.path.getsize(path) != int(f["size_bytes"]):
            fail(f"size mismatch {path}")
        le, n = decode(path, f["filename"], date)
        c = classify(le)
        drop = c["n"] < MIN_ROWS or c["missing"] > MAX_MISSING_FRACTION or c["distinct"] < MIN_DISTINCT_VALID
        if drop:
            expect_drop.append(f["date"])
            if f["date"] in by_date:
                fail(f"{f['date']} should have been dropped by the day policy")
            continue
        expect_kept.append(f["date"])
        row = by_date.get(f["date"])
        if row is None:
            fail(f"{f['date']} missing from index")
        sample = os.path.join(root, row["sample_path"])
        got = open(sample, "rb").read()
        if got != le:
            fail(f"{row['sample_path']} differs from independent decode")
        if c["top"] >= 0.8 or c["distinct"] < MIN_DISTINCT_VALID or c["min"] == c["max"]:
            fail(f"{row['sample_path']} degenerate: {c}")
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
               "bit_width": 32, "float_format": "ieee754", "endianness": "little",
               "element_size_bytes": 4, "sample_size_bytes": len(le), "value_count": n,
               "fill_count": c["fill"], "source_file": f["filename"],
               "sha256": hashlib.sha256(le).hexdigest()}
        for k, v in exp.items():
            if row.get(k) != v:
                fail(f"index {f['date']} {k}={row.get(k)!r} expected {v!r}")
        if row["min"] != c["min"] or row["max"] != c["max"]:
            fail(f"index {f['date']} min/max mismatch")
        if row["nan_count"] + row["inf_count"] != c["nonfinite"]:
            fail(f"index {f['date']} non-finite count mismatch")
        if not row["sample_path"] == f"samples/{DATASET_ID}/{SERIES_ID}/{date.strftime('%Y%m%d')}.f32":
            fail(f"unexpected sample path {row['sample_path']}")
    if sorted(by_date) != sorted(expect_kept):
        fail("index dates differ from re-derived kept days")
    if len(expect_kept) < a.min_kept:
        fail(f"only {len(expect_kept)} kept days")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(x for x in os.listdir(sample_dir))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in index):
        fail("stray or missing files in sample directory")
    stats = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")))
    if stats["kept_days"] != len(expect_kept) or sorted(d["date"] for d in stats["dropped_days"]) != sorted(expect_drop):
        fail("ingest_stats kept/dropped mismatch")
    total = sum(r["sample_size_bytes"] for r in index)
    values = sorted(r["value_count"] for r in index)
    if total > 1_000_000_000 or values[len(values) // 2] < 1000:
        fail("cap or median floor violated")
    man = tomllib.load(open(a.manifest, "rb"))
    (ser,) = [s for s in man["series"] if s["id"] == SERIES_ID]
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total:
        fail(f"manifest counts {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(index)}/{total}")
    print(f"verify ok: kept={len(expect_kept)} dropped={len(expect_drop)} values={sum(values)} "
          f"bytes={total} median={values[len(values) // 2]}")


if __name__ == "__main__":
    main()
