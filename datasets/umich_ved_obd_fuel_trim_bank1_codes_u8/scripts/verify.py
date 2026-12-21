#!/usr/bin/env python3
"""Independently re-derive and check the VED fuel-trim code samples.

Independence from build.py:
- decoding: Python's lzma module on the raw LZMA2 stream (scripts/ved7z.py),
  split into members by the 7z header's unpacked sizes and checked against
  each member CRC32, instead of bsdtar/libarchive;
- parsing: the csv module on decoded text, columns located with a DictReader-style
  header map, instead of manual byte splitting;
- conversion: decimal.Decimal (code = v * 1.28 + 128 must be integral)
  instead of fractions.Fraction.

Then it applies the same missing-value policy (NaN or empty cell = not reported
on that row) and retention rule (>= 1000 codes and >= 2 distinct codes per
vehicle), and checks the sample set, bytes, index rows, stored-code min/max and
manifest totals. It rejects constant or degenerate output.
"""
from __future__ import annotations

import argparse
import codecs
import csv
import hashlib
import json
import statistics
import sys
import tomllib
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ved7z  # noqa: E402

DATASET_ID = "umich_ved_obd_fuel_trim_bank1_codes_u8"
ARCHIVES = ["VED_DynamicData_Part1.7z", "VED_DynamicData_Part2.7z"]
COLUMNS = {
    "stft_bank1_code_u8": "Short Term Fuel Trim Bank 1[%]",
    "ltft_bank1_code_u8": "Long Term Fuel Trim Bank 1[%]",
}
MIN_VALUES = 1000
FLOOR_VALUES = 10_000
FLOOR_MEDIAN = 1000
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def to_code(text: str, cache: dict[str, int]) -> int:
    if text in cache:
        return cache[text]
    try:
        d = Decimal(text)
    except InvalidOperation:
        fail(f"unparseable fuel-trim cell {text!r}")
    if not d.is_finite():
        fail(f"non-finite fuel-trim cell {text!r}")
    scaled = d * Decimal("1.28")
    if scaled != scaled.to_integral_value():
        fail(f"fuel-trim value {text!r} is off the 100/128 % lattice")
    code = int(scaled) + 128
    if code < 0 or code > 255:
        fail(f"fuel-trim value {text!r} maps to code {code} outside 0..255")
    cache[text] = code
    return code


def text_lines(chunks):
    """Yield decoded text lines (newline stripped) from a byte-chunk iterator."""
    decoder = codecs.getincrementaldecoder("ascii")()
    carry = ""
    for chunk in chunks:
        carry += decoder.decode(chunk)
        parts = carry.split("\n")
        carry = parts.pop()
        yield from parts
    carry += decoder.decode(b"", final=True)
    if carry:
        yield carry


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    repo_root = Path(args.repo_root)
    data_root = Path(args.data_dir) if Path(args.data_dir).is_absolute() else repo_root / args.data_dir
    recipe = Path(__file__).resolve().parent.parent
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    pins = ved7z.load_pins(recipe / "scripts" / "members.tsv")
    downloads = data_root / "downloads" / DATASET_ID

    if to_code("0", {}) != 128:
        fail("0 % does not map to code 128")
    if to_code("-100", {}) != 0 or to_code("99.21875", {}) != 255:
        fail("J1979 endpoints do not map to 0 / 255")

    derived: dict[str, dict[int, bytearray]] = {sid: {} for sid in COLUMNS}
    caches: dict[str, dict[str, int]] = {sid: {} for sid in COLUMNS}
    n_members = 0
    for archive_name in ARCHIVES:
        archive = downloads / archive_name
        layout = ved7z.read_layout(archive)
        ved7z.check_against_pins(layout, pins[archive_name])
        for member, chunks in ved7z.iter_members(archive, layout):
            n_members += 1
            reader = csv.reader(text_lines(chunks))
            header = [h.strip() for h in next(reader)]
            pos = {name: i for i, name in enumerate(header)}
            if len(header) != 22 or "VehId" not in pos or any(c not in pos for c in COLUMNS.values()):
                fail(f"{member['name']}: unexpected header {header}")
            vi = pos["VehId"]
            targets = [(sid, pos[col]) for sid, col in COLUMNS.items()]
            rows = 0
            for rec in reader:
                if not rec:
                    continue
                if len(rec) != 22:
                    fail(f"{member['name']}: row with {len(rec)} fields")
                if rec[0] == "DayNum":
                    fail(f"{member['name']}: repeated header inside member")
                rows += 1
                veh = int(rec[vi])
                for sid, ci in targets:
                    cell = rec[ci].strip()
                    if cell == "NaN" or cell == "":
                        continue
                    derived[sid].setdefault(veh, bytearray()).append(to_code(cell, caches[sid]))
            print(f"{member['name']}: {rows} rows, CRC32 ok", flush=True)
    if n_members != 54:
        fail(f"expected 54 weekly members, decoded {n_members}")

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key = {}
    for row in rows:
        missing = [k for k in INDEX_KEYS if k not in row]
        if missing:
            fail(f"index row lacks {missing}")
        if row["dataset_id"] != DATASET_ID or row["numeric_kind"] != "uint" or row["bit_width"] != 8 \
                or row["endianness"] != "little" or row["element_size_bytes"] != 1:
            fail(f"bad index typing {row}")
        if row["series_id"] not in COLUMNS:
            fail(f"index row for unknown series {row['series_id']!r}")
        key = (row["series_id"], int(row["vehid"]))
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = row

    series_manifest = {s["id"]: s for s in manifest["series"]}
    if set(series_manifest) != set(COLUMNS):
        fail(f"manifest series {sorted(series_manifest)} != {sorted(COLUMNS)}")
    for sid in COLUMNS:
        expected = {veh: bytes(buf) for veh, buf in derived[sid].items()
                    if len(buf) >= MIN_VALUES and len(set(buf)) >= 2}
        got_keys = {veh for (s, veh) in by_key if s == sid}
        if got_keys != set(expected):
            fail(f"{sid}: sample set differs (missing {sorted(set(expected) - got_keys)[:10]}, "
                 f"extra {sorted(got_keys - set(expected))[:10]})")
        sample_dir = data_root / "samples" / DATASET_ID / sid
        on_disk = sorted(p.name for p in sample_dir.iterdir())
        if on_disk != sorted(f"vehid_{veh:05d}.bin" for veh in expected):
            fail(f"{sid}: unexpected files in {sample_dir}")
        sizes = []
        total = 0
        for veh, data in expected.items():
            row = by_key[(sid, veh)]
            path = data_root / row["sample_path"]
            stored = path.read_bytes()
            if stored != data:
                fail(f"{sid} VehId {veh}: stored bytes differ from the independent re-derivation")
            if row["value_count"] != len(stored) or row["sample_size_bytes"] != len(stored):
                fail(f"{sid} VehId {veh}: index sizes wrong")
            if row["min"] != min(stored) or row["max"] != max(stored) or row["distinct_codes"] != len(set(stored)):
                fail(f"{sid} VehId {veh}: index min/max/distinct not computed from stored codes")
            if row["sha256"] != hashlib.sha256(stored).hexdigest():
                fail(f"{sid} VehId {veh}: sha256 mismatch")
            if len(set(stored)) < 2:
                fail(f"{sid} VehId {veh}: constant sample")
            sizes.append(len(stored))
            total += len(stored)
        m = series_manifest[sid]
        if m.get("role") != "primary" or m.get("numeric_kind") != "uint" or m.get("bit_width") != 8:
            fail(f"{sid}: manifest typing")
        if m.get("sample_count") != len(sizes) or m.get("total_size_bytes") != total:
            fail(f"{sid}: manifest sample_count/total_size_bytes {m.get('sample_count')}/{m.get('total_size_bytes')} "
                 f"!= realized {len(sizes)}/{total}")
        if total < FLOOR_VALUES or statistics.median(sizes) < FLOOR_MEDIAN:
            fail(f"{sid}: below floor (total {total}, median {statistics.median(sizes)})")
        allcodes = set()
        for data in expected.values():
            allcodes.update(data)
        if 128 not in allcodes or len(allcodes) < 10:
            fail(f"{sid}: degenerate code alphabet {sorted(allcodes)}")
        print(f"{sid}: {len(sizes)} samples, {total} values, median {statistics.median(sizes)}, "
              f"codes {min(allcodes)}..{max(allcodes)} ({len(allcodes)} distinct)", flush=True)
    if len(rows) != len(by_key):
        fail("index inconsistency")
    extra_dirs = sorted(p.name for p in (data_root / "samples" / DATASET_ID).iterdir() if p.name not in COLUMNS)
    if extra_dirs:
        fail(f"unexpected series directories {extra_dirs}")
    stft = {veh for (s, veh) in by_key if s == "stft_bank1_code_u8"}
    ltft = {veh for (s, veh) in by_key if s == "ltft_bank1_code_u8"}
    same = sum(1 for v in stft & ltft
               if (data_root / by_key[("stft_bank1_code_u8", v)]["sample_path"]).read_bytes()
               == (data_root / by_key[("ltft_bank1_code_u8", v)]["sample_path"]).read_bytes())
    if same:
        fail(f"{same} vehicles have byte-identical STFT and LTFT samples")
    print("verify OK", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
