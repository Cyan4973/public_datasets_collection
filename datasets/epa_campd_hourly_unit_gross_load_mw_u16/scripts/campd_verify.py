#!/usr/bin/env python3
"""Independently re-derive and check the CAMPD gross-load uint16 samples.

Separate implementation of the policy in campd_build.py (csv.DictReader by
header name, datetime-keyed dict per unit, explicit string tests). It then:
  * re-derives every kept unit-year and byte-compares it with its sample file;
  * checks the sample directory has exactly the expected files;
  * checks every index row (fields, sizes, counts, sha256);
  * checks the manifest's sample_count / total_size_bytes for the series;
  * rejects constant/degenerate samples (mode share > 0.75, < 16 distinct,
    < 1000 values) and byte-identical samples.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
import json
import re
import struct
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

DATASET_ID = "epa_campd_hourly_unit_gross_load_mw_u16"
SERIES_ID = "epa_campd_unit_gross_load_mw_u16"
YEAR = 2023
DIGITS = re.compile(r"[0-9]+")
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count")


def all_hours() -> list[datetime.datetime]:
    start = datetime.datetime(YEAR, 1, 1)
    out = []
    t = start
    while t.year == YEAR:
        out.append(t)
        t += datetime.timedelta(hours=1)
    return out


HOURS = all_hours()


def is_operating(op: str) -> bool:
    return bool(op) and float(op) > 0


def cell_value(load: str, op: str):
    """Return int MW, 'missing' or 'invalid'."""
    if not load:
        return "missing" if is_operating(op) else 0
    if DIGITS.fullmatch(load) is None:
        return "invalid"
    n = int(load)
    if n > 65535:
        return "invalid"
    return n


def encode_unit(unit: str) -> str:
    return "".join(c if re.fullmatch(r"[A-Za-z0-9-]", c) else "".join("_%02X" % b for b in c.encode()) for c in unit)


def derive_state(path: Path, state: str):
    per_unit: dict[tuple[int, str], dict] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for rec in csv.DictReader(fh):
            if rec["State"] != state:
                raise SystemExit(f"{path}: wrong state {rec['State']}")
            key = (int(rec["Facility ID"]), rec["Unit ID"])
            info = per_unit.setdefault(key, {"hours": {}, "conflict": False, "invalid": False, "operating": 0,
                                              "unit_type": rec["Unit Type"]})
            y, m, d = (int(x) for x in rec["Date"].split("-"))
            when = datetime.datetime(y, m, d, int(rec["Hour"]))
            if when.year != YEAR:
                raise SystemExit(f"{path}: date outside {YEAR}")
            val = cell_value(rec["Gross Load (MW)"], rec["Operating Time"])
            if when in info["hours"]:
                if info["hours"][when] != val:
                    info["conflict"] = True
                continue
            info["hours"][when] = val
            if val == "invalid":
                info["invalid"] = True
            if is_operating(rec["Operating Time"]):
                info["operating"] += 1
    return per_unit


def keep(info) -> tuple[bool, list[int], int, str]:
    if info["invalid"]:
        return False, [], 0, "invalid"
    if info["conflict"]:
        return False, [], 0, "conflict"
    if len(info["hours"]) != len(HOURS):
        return False, [], 0, "incomplete"
    seq = [info["hours"][h] for h in HOURS]
    n_missing = seq.count("missing")
    if n_missing * 100 > info["operating"]:
        return False, [], n_missing, "not_reported"
    vals = [v for v in seq if v != "missing"]
    if len(vals) < 1000:
        return False, [], n_missing, "short"
    c = Counter(vals)
    if c.most_common(1)[0][1] * 4 > 3 * len(vals):
        return False, [], n_missing, "dominant"
    if len(c) < 16:
        return False, [], n_missing, "few_distinct"
    return True, vals, n_missing, ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--sources", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    errors: list[str] = []

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {}
    for r in rows:
        for f in REQUIRED_INDEX:
            if f not in r:
                errors.append(f"index row missing {f}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            errors.append(f"index row type fields wrong: {r['sample_path']}")
        if r["sample_path"] in by_path:
            errors.append(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    sources = list(csv.DictReader(args.sources.open(newline=""), delimiter="\t"))
    expected: dict[str, bytes] = {}
    seen_hash: set[str] = set()
    for src in sources:
        state = src["state"]
        path = root / "downloads" / DATASET_ID / Path(src["url"]).name
        print(f"[{datetime.datetime.now().isoformat(timespec='seconds')}] re-deriving {state}", flush=True)
        per_unit = derive_state(path, state)
        for key in sorted(per_unit):
            ok, vals, n_missing, _ = keep(per_unit[key])
            if not ok:
                continue
            payload = struct.pack("<%dH" % len(vals), *vals)
            h = hashlib.sha256(payload).hexdigest()
            if h in seen_hash:
                continue  # duplicate payload: build keeps only the first in sample order
            seen_hash.add(h)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{state}_{key[0]}_{encode_unit(key[1])}.bin"
            expected[rel] = payload
            r = by_path.get(rel)
            if r is None:
                errors.append(f"expected sample not indexed: {rel}")
                continue
            if r["value_count"] != len(vals) or r["sample_size_bytes"] != 2 * len(vals):
                errors.append(f"index counts wrong: {rel}")
            if r.get("omitted_missing_hours") != n_missing or r.get("sha256") != h:
                errors.append(f"index missing-hours/sha256 wrong: {rel}")
            if r.get("min") != min(vals) or r.get("max") != max(vals):
                errors.append(f"index min/max wrong: {rel}")

    if set(by_path) != set(expected):
        extra = sorted(set(by_path) - set(expected))[:5]
        lack = sorted(set(expected) - set(by_path))[:5]
        errors.append(f"index/derivation mismatch: extra={extra} missing={lack}")

    sample_dir = root / "samples" / DATASET_ID
    on_disk = {str(p.relative_to(root)) for p in sample_dir.rglob("*") if p.is_file()}
    if on_disk != set(expected):
        errors.append(f"sample files mismatch: extra={sorted(on_disk - set(expected))[:5]} "
                      f"missing={sorted(set(expected) - on_disk)[:5]}")

    total_bytes = 0
    for rel, payload in expected.items():
        p = root / rel
        if not p.is_file():
            continue
        data = p.read_bytes()
        total_bytes += len(data)
        if data != payload:
            errors.append(f"payload differs from re-derivation: {rel}")
            continue
        vals = struct.unpack("<%dH" % (len(data) // 2), data)
        c = Counter(vals)
        if len(c) < 16 or c.most_common(1)[0][1] * 4 > 3 * len(vals) or len(vals) < 1000:
            errors.append(f"degenerate sample: {rel}")

    manifest = tomllib.loads(args.manifest.read_text())
    ser = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(ser) != 1:
        errors.append("manifest must declare exactly one series " + SERIES_ID)
    else:
        s = ser[0]
        if s.get("sample_count") != len(expected):
            errors.append(f"manifest sample_count {s.get('sample_count')} != realized {len(expected)}")
        if s.get("total_size_bytes") != total_bytes:
            errors.append(f"manifest total_size_bytes {s.get('total_size_bytes')} != realized {total_bytes}")
        for f in ("role", "representation_class", "natural_record_kind", "source_format", "source_field"):
            if not s.get(f):
                errors.append(f"manifest series lacks {f}")

    nvals = total_bytes // 2
    print(f"samples={len(expected)} values={nvals} bytes={total_bytes} distinct_payloads={len(seen_hash)}")
    if len(expected) < 5 or nvals < 10000:
        errors.append("below floor")
    if errors:
        for e in errors[:50]:
            print("ERROR:", e, file=sys.stderr)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print("verify OK")


if __name__ == "__main__":
    main()
