"""Semantic validation of one downloaded ONS GERACAO_USINA-2 resource.

Usage:
  validate_download.py parquet --month YYYY_MM <path>
  validate_download.py csv --month YYYY_MM <path>
  validate_download.py dictionary <path>

Prints one 'ok ...' line (bytes, md5, sha256 and content facts) or exits
non-zero. Transport success is not enough: a parquet must carry the
documented 12-column schema, exactly the hourly instants of its month in
non-decreasing order, and parseable val_geracao text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ons_pq  # noqa: E402

VALUE_RE = re.compile(rb"^-?\d+(\.\d+)?([eE][+-]?\d+)?$")


def hashes(path):
    md5 = hashlib.md5()
    sha = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            md5.update(chunk)
            sha.update(chunk)
    return md5.hexdigest(), sha.hexdigest()


def fail(msg):
    print(f"INVALID: {msg}", file=sys.stderr)
    raise SystemExit(1)


def validate_parquet(path, ym):
    year, month = int(ym[:4]), int(ym[5:7])
    fh, info, cols = ons_pq.open_month(path)
    rows = info["num_rows"]
    if rows < 300_000:
        fail(f"{path}: only {rows} rows")
    if "parquet-cpp-arrow" not in info["created_by"]:
        fail(f"{path}: unexpected writer {info['created_by']!r}")
    hours = ons_pq.month_hours(year, month)
    prev = None
    seen = set()
    for raw in ons_pq.iter_int96_column(fh, cols["din_instante"]):
        if raw is None:
            fail(f"{path}: null din_instante")
        if raw != prev:
            dt = ons_pq.int96_to_datetime(raw)
            if prev is not None and dt < ons_pq.int96_to_datetime(prev):
                fail(f"{path}: din_instante not non-decreasing at {dt}")
            seen.add(dt)
            prev = raw
    if sorted(seen) != hours:
        fail(f"{path}: {len(seen)} distinct instants, expected the {len(hours)} hours of {ym}")
    vals = ons_pq.read_strings(fh, cols["val_geracao"])
    bad = [v for v in vals if v not in (None, b"") and not VALUE_RE.match(v)]
    if bad:
        fail(f"{path}: {len(bad)} unparseable val_geracao strings, e.g. {bad[:3]}")
    empty = sum(1 for v in vals if v in (None, b""))
    if empty > rows // 10:
        fail(f"{path}: {empty} of {rows} val_geracao values missing")
    md5, sha = hashes(path)
    print(f"ok kind=parquet month={ym} bytes={os.path.getsize(path)} md5={md5} sha256={sha} rows={rows} hours={len(hours)} missing_values={empty}")


def validate_csv(path, ym):
    header = ";".join(ons_pq.EXPECTED_COLUMNS)
    rows = 0
    prefix = f"{ym[:4]}-{ym[5:7]}-"
    with open(path, "rb") as fh:
        first = fh.readline().rstrip(b"\r\n").decode("utf-8-sig")
        if first != header:
            fail(f"{path}: unexpected CSV header {first[:200]!r}")
        for line in fh:
            if not line.strip():
                continue
            if not line.startswith(prefix.encode()):
                fail(f"{path}: row outside {ym}: {line[:80]!r}")
            rows += 1
    if rows < 300_000:
        fail(f"{path}: only {rows} CSV rows")
    md5, sha = hashes(path)
    print(f"ok kind=csv month={ym} bytes={os.path.getsize(path)} md5={md5} sha256={sha} rows={rows}")


def validate_dictionary(path):
    with open(path, "rb") as fh:
        doc = json.loads(fh.read().decode("utf-8-sig"))
    codes = [e["codigo"] for e in doc["dicionario_simplificado"]]
    if codes != ons_pq.EXPECTED_COLUMNS:
        fail(f"{path}: data dictionary columns {codes}")
    unit = [e["descricao"] for e in doc["dicionario_simplificado"] if e["codigo"] == "val_geracao"][0]
    if "MWmed" not in unit:
        fail(f"{path}: val_geracao unit not MWmed: {unit!r}")
    md5, sha = hashes(path)
    print(f"ok kind=dictionary bytes={os.path.getsize(path)} md5={md5} sha256={sha} columns={len(codes)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["parquet", "csv", "dictionary"])
    ap.add_argument("--month", help="YYYY_MM (parquet and csv)")
    ap.add_argument("path")
    args = ap.parse_args()
    if args.kind != "dictionary" and not re.fullmatch(r"\d{4}_\d{2}", args.month or ""):
        fail("--month YYYY_MM is required for parquet and csv")
    if args.kind == "parquet":
        validate_parquet(args.path, args.month)
    elif args.kind == "csv":
        validate_csv(args.path, args.month)
    else:
        validate_dictionary(args.path)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, IndexError, OSError) as exc:
        fail(f"{type(exc).__name__}: {exc}")
