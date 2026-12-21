#!/usr/bin/env python3
"""Build FCC PRS clock-auction bid-price samples (uint32 LE, one file per auction).

Pure standard library. Reads only the pinned local files (zip or plain CSV) listed in auctions.tsv.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

DATASET_ID = "fcc_prs_spectrum_auction_bid_price_usd_u32"
SERIES_ID = "bid_price_usd_u32"
U32_MAX = 2**32 - 1
INT_RE = re.compile(r"[0-9]+")


def read_table(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SystemExit(f"empty auction table {path}")
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def open_csv_text(path: Path, entry: dict[str, str]):
    """Return a text stream over the CSV: the zip's single member, or the plain CSV file."""
    container = entry["container"]
    if container == "zip":
        zf = zipfile.ZipFile(path)
        names = zf.namelist()
        if names != [entry["member"]]:
            raise SystemExit(f"{path}: members {names} != [{entry['member']}]")
        raw = zf.open(entry["member"])
    elif container == "csv":
        raw = path.open("rb")
    else:
        raise SystemExit(f"{path}: unknown container {container!r}")
    return io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")


def extract_prices(src_path: Path, entry: dict[str, str]) -> tuple[list[int], dict]:
    auction_id = entry["auction_id"]
    expected_header = entry["header"].split(",")
    price_col = entry["price_column"]
    with open_csv_text(src_path, entry) as text:
        reader = csv.reader(text)
        header = next(reader)
        if header != expected_header:
            raise SystemExit(f"{src_path}: header mismatch {header}")
        pi = header.index(price_col)
        ri = header.index("round")
        ai = header.index("auction_id")
        # Auction 1002 restarts round numbering in each of its four stages;
        # files without a stage column are a single stage.
        si = header.index("stage") if "stage" in header else None
        pairs: list[tuple[tuple[int, int], int]] = []
        for line_no, row in enumerate(reader, start=2):
            if len(row) != len(header):
                raise SystemExit(f"{src_path}:{line_no}: {len(row)} fields, expected {len(header)}")
            if row[ai] != auction_id:
                raise SystemExit(f"{src_path}:{line_no}: auction_id {row[ai]!r}")
            rnd_s, price_s = row[ri], row[pi]
            stage_s = row[si] if si is not None else "0"
            if not INT_RE.fullmatch(rnd_s):
                raise SystemExit(f"{src_path}:{line_no}: bad round {rnd_s!r}")
            if not INT_RE.fullmatch(stage_s):
                raise SystemExit(f"{src_path}:{line_no}: bad stage {stage_s!r}")
            if not INT_RE.fullmatch(price_s):
                # blank, fractional, signed or otherwise non-integer price: fatal, never coerced
                raise SystemExit(f"{src_path}:{line_no}: non-whole-dollar price {price_s!r}")
            price = int(price_s)
            if price > U32_MAX:
                raise SystemExit(f"{src_path}:{line_no}: price {price} exceeds uint32; refusing to clip")
            pairs.append(((int(stage_s), int(rnd_s)), price))
    if len(pairs) != int(entry["data_rows"]):
        raise SystemExit(f"{src_path}: {len(pairs)} rows != pinned {entry['data_rows']}")
    # Stable sort: (stage, round) ascending, the FCC's published intra-round row order kept.
    pairs.sort(key=lambda p: p[0])
    values = [p[1] for p in pairs]
    rounds = [p[0] for p in pairs]
    counts = collections.Counter(values)
    stats = {
        "auction_id": int(auction_id),
        "rows": len(values),
        "stages": sorted({r[0] for r in rounds}),
        "rounds_min": min(r[1] for r in rounds),
        "rounds_max": max(r[1] for r in rounds),
        "distinct_rounds": len(set(rounds)),
        "min": min(values),
        "max": max(values),
        "distinct_values": len(counts),
        "top_value": counts.most_common(1)[0][0],
        "top_fraction": round(counts.most_common(1)[0][1] / len(values), 6),
        "multiple_of_1000_fraction": round(sum(1 for v in values if v % 1000 == 0) / len(values), 6),
    }
    return values, stats


def source_resource(url: str) -> str:
    prefix = "https://auctiondata.fcc.gov/public/"
    if not url.startswith(prefix) or not url.endswith("/download"):
        raise SystemExit(f"unexpected PRS url {url}")
    return url[len(prefix):-len("/download")]


def build(args: argparse.Namespace) -> None:
    table = read_table(Path(args.table))
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    samples_dir.mkdir(parents=True, exist_ok=True)
    for stale in samples_dir.glob("*.bin"):
        stale.unlink()
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    index_rows = []
    all_stats = []
    for entry in table:
        a = entry["auction_id"]
        src_path = downloads / f"auction{a}_{entry['resource']}.{entry['container']}"
        if not src_path.is_file():
            raise SystemExit(f"missing local download {src_path}")
        if src_path.stat().st_size != int(entry["size_bytes"]):
            raise SystemExit(f"{src_path}: size mismatch")
        if sha256_file(src_path) != entry["sha256"]:
            raise SystemExit(f"{src_path}: sha256 mismatch")
        values, stats = extract_prices(src_path, entry)
        arr = array.array("I", values)
        if arr.itemsize != 4:
            raise SystemExit("array('I') is not 4 bytes on this platform")
        if sys.byteorder != "little":
            arr.byteswap()
        out = samples_dir / f"auction_{a}.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(arr.tobytes())
        tmp.replace(out)
        size = out.stat().st_size
        rel = out.relative_to(data_root).as_posix()
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": size,
            "value_count": len(values),
            "auction_id": int(a),
            "band": entry["band"],
            "source_resource": source_resource(entry["url"]),
            "source_field": f"{entry['member']}:{entry['price_column']}",
            "min": stats["min"],
            "max": stats["max"],
            "distinct_values": stats["distinct_values"],
            "top_fraction": stats["top_fraction"],
        })
        all_stats.append(stats)
        print(f"auction={a} rows={stats['rows']} stages={stats['stages']} rounds={stats['rounds_min']}..{stats['rounds_max']} "
              f"min={stats['min']} max={stats['max']} distinct={stats['distinct_values']} "
              f"top_fraction={stats['top_fraction']} bytes={size}")

    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    summary = {"dataset_id": DATASET_ID, "sample_count": len(index_rows),
               "total_values": total_values, "total_size_bytes": total_bytes,
               "auctions": all_stats}
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"samples={len(index_rows)} total_values={total_values} total_bytes={total_bytes}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    build(ap.parse_args())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
