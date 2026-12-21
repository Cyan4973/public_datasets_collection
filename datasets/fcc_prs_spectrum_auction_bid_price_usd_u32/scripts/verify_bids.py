#!/usr/bin/env python3
"""Independent verifier for fcc_prs_spectrum_auction_bid_price_usd_u32.

Re-derives every sample with a different code path (DictReader, Decimal parsing,
per-(stage, round) bucketing instead of a stable sort, struct packing) and compares bytes,
index fields, manifest totals and degeneracy criteria.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import statistics
import struct
import tomllib
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "fcc_prs_spectrum_auction_bid_price_usd_u32"
SERIES_ID = "bid_price_usd_u32"
U32_MAX = 4294967295
REQUIRED_INDEX = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                  "endianness", "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def whole_dollars(s: str, where: str) -> int:
    try:
        d = Decimal(s)
    except InvalidOperation:
        fail(f"{where}: unparseable price {s!r}")
    if not d.is_finite() or d != d.to_integral_value() or str(int(d)) != s:
        fail(f"{where}: price {s!r} is not a plain whole-dollar integer")
    v = int(d)
    if v < 0 or v > U32_MAX:
        fail(f"{where}: price {v} outside uint32")
    return v


def rederive(src_path: Path, entry: dict[str, str]) -> list[int]:
    raw = src_path.read_bytes()
    if len(raw) != int(entry["size_bytes"]) or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
        fail(f"{src_path}: size/sha256 differs from auctions.tsv")
    if entry["container"] == "zip":
        if raw[:4] != b"PK\x03\x04":
            fail(f"{src_path}: not a zip")
        zf = zipfile.ZipFile(io.BytesIO(raw))
        if zf.namelist() != [entry["member"]]:
            fail(f"{src_path}: unexpected zip members {zf.namelist()}")
        data = zf.read(entry["member"])
    elif entry["container"] == "csv":
        data = raw
    else:
        fail(f"{src_path}: unknown container {entry['container']!r}")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    text = data.decode("utf-8")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames != entry["header"].split(","):
        fail(f"{src_path}: header differs")
    # Bucket by (stage, round): 1002 restarts round numbers in each stage;
    # files without a stage column are one stage.
    has_stage = "stage" in reader.fieldnames
    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    n = 0
    for i, rec in enumerate(reader):
        if None in rec or any(v is None for v in rec.values()):
            fail(f"{src_path}: ragged row {i}")
        if rec["auction_id"] != entry["auction_id"]:
            fail(f"{src_path}: foreign auction_id in row {i}")
        stage = int(rec["stage"]) if has_stage else 0
        buckets[(stage, int(rec["round"]))].append(
            whole_dollars(rec[entry["price_column"]], f"{src_path} row {i}"))
        n += 1
    if n != int(entry["data_rows"]):
        fail(f"{src_path}: {n} rows != pinned {entry['data_rows']}")
    out: list[int] = []
    for rnd in sorted(buckets):
        out.extend(buckets[rnd])
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    args = ap.parse_args()

    data_root = Path(args.data_root)
    with open(args.table, encoding="utf-8", newline="") as fh:
        table = list(csv.DictReader(fh, delimiter="\t"))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one bid_price_usd_u32 series")
    ms = series[0]
    if (ms["numeric_kind"], ms["bit_width"], ms["endianness"], ms["role"]) != ("uint", 32, "little", "primary"):
        fail("manifest series typing differs")

    rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(table):
        fail(f"index has {len(rows)} rows, expected {len(table)}")
    by_auction = {str(r.get("auction_id")): r for r in rows}

    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = sorted(f"auction_{e['auction_id']}.bin" for e in table)
    if on_disk != expected_names:
        fail(f"sample dir contents {on_disk} != {expected_names}")

    sizes = []
    total_bytes = 0
    for entry in table:
        a = entry["auction_id"]
        row = by_auction.get(a)
        if row is None:
            fail(f"auction {a} missing from index")
        missing = REQUIRED_INDEX - row.keys()
        if missing:
            fail(f"index row {a} lacks {sorted(missing)}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 32, "little", 4):
            fail(f"index row {a} typing differs")
        expected_rel = f"samples/{DATASET_ID}/{SERIES_ID}/auction_{a}.bin"
        if row["sample_path"] != expected_rel:
            fail(f"index row {a} path {row['sample_path']}")
        blob = (data_root / expected_rel).read_bytes()
        if len(blob) != row["sample_size_bytes"] or len(blob) != 4 * row["value_count"]:
            fail(f"auction {a}: size fields inconsistent")
        stored = list(struct.unpack(f"<{len(blob) // 4}I", blob))
        derived = rederive(Path(args.downloads) / f"auction{a}_{entry['resource']}.{entry['container']}", entry)
        if stored != derived:
            first = next(i for i, (x, y) in enumerate(zip(stored + [None], derived + [None])) if x != y)
            fail(f"auction {a}: stored values differ from re-derivation at element {first}")
        c = Counter(stored)
        top = c.most_common(1)[0][1] / len(stored)
        if len(c) < 100:
            fail(f"auction {a}: only {len(c)} distinct values")
        if top >= 0.8:
            fail(f"auction {a}: one value fills {top:.3f} of the sample")
        if row["min"] != min(stored) or row["max"] != max(stored) or row["distinct_values"] != len(c):
            fail(f"auction {a}: index min/max/distinct differ")
        sizes.append(len(stored))
        total_bytes += len(blob)
        print(f"ok auction={a} values={len(stored)} min={min(stored)} max={max(stored)} "
              f"distinct={len(c)} top_fraction={top:.4f}")

    total_values = sum(sizes)
    if total_values < 10000 and total_bytes < 100000:
        fail("below primary floor")
    if statistics.median(sizes) < 1000:
        fail("median sample below 1000 values")
    if ms["sample_count"] != len(sizes) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes ({ms['sample_count']}, {ms['total_size_bytes']}) "
             f"!= realized ({len(sizes)}, {total_bytes})")
    print(f"verify_ok samples={len(sizes)} total_values={total_values} total_bytes={total_bytes} "
          f"median_values={statistics.median(sizes)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
