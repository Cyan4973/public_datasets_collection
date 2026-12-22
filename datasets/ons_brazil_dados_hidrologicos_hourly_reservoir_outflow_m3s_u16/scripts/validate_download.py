"""Semantic validation of one downloaded resource; prints a one-line summary.

Usage:
  validate_download.py parquet --month YYYY_MM <file>
  validate_download.py csv --month YYYY_MM <file>
  validate_download.py dictionary <file>
  validate_download.py ckan <file>          (package_show JSON)
Exit status 1 (and a message on stderr) if the payload is not what the recipe
expects; HTML/XML error bodies fail every check.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ons_hidro  # noqa: E402


def fail(msg: str) -> None:
    print(f"validate: {msg}", file=sys.stderr)
    sys.exit(1)


def check_parquet(path: str, month: str) -> str:
    try:
        fh, info, cols, leaves = ons_hidro.open_parquet(path)
        ts = ons_hidro.read_column(fh, cols, leaves, "din_instante")
        vals = ons_hidro.read_column(fh, cols, leaves, ons_hidro.VALUE_COLUMN)
    except Exception as exc:  # noqa: BLE001
        fail(f"{path}: parquet decode failed: {exc}")
    lo, hi = ons_hidro.month_window(month)
    stamps = [ons_hidro.int96_to_datetime(b) for b in ts if b is not None]
    if len(stamps) != len(ts):
        fail(f"{path}: {len(ts) - len(stamps)} null din_instante")
    tmin, tmax = min(stamps), max(stamps)
    if tmin < lo or tmax > hi:
        fail(f"{path}: din_instante {tmin}..{tmax} outside month {month}")
    present = sum(1 for v in vals if v is not None)
    if present < ons_hidro.MIN_ROWS // 2:
        fail(f"{path}: only {present} non-null {ons_hidro.VALUE_COLUMN}")
    return f"rows={info['num_rows']} present={present} din={tmin.isoformat()}..{tmax.isoformat()} writer={info['created_by'].replace(' ', '_')}"


def check_csv(path: str, month: str) -> str:
    with open(path, "rb") as fh:
        raw = fh.read()
    text = raw.decode("utf-8-sig")
    first = text[:4096].lower()
    if first.lstrip().startswith("<") or "<html" in first or "<?xml" in first:
        fail(f"{path}: HTML/XML body")
    rd = csv.reader(io.StringIO(text), delimiter=";")
    header = [h.strip() for h in next(rd)]
    if header != ons_hidro.EXPECTED_COLUMNS:
        fail(f"{path}: unexpected header {header}")
    ti = header.index("din_instante")
    n = 0
    prefix = month.replace("_", "-")
    nxt = ons_hidro.month_window(month)[1].strftime("%Y-%m-%d 00:00:00")
    for row in rd:
        n += 1
        if len(row) != len(header):
            fail(f"{path}: row {n} has {len(row)} fields")
        t = row[ti].strip()
        if not (t.startswith(prefix) or t == nxt):
            fail(f"{path}: row {n} din_instante {t!r} outside {month}")
    if n < ons_hidro.MIN_ROWS:
        fail(f"{path}: only {n} rows")
    return f"rows={n}"


def check_dictionary(path: str) -> str:
    doc = json.load(open(path, encoding="utf-8"))
    codes = {e["codigo"]: e["descricao"] for e in doc["dicionario_simplificado"]}
    if list(codes) != ons_hidro.EXPECTED_COLUMNS:
        fail(f"{path}: unexpected column list {list(codes)}")
    if "m3/s" not in codes[ons_hidro.VALUE_COLUMN]:
        fail(f"{path}: {ons_hidro.VALUE_COLUMN} unit is not m3/s: {codes[ons_hidro.VALUE_COLUMN]!r}")
    return f"columns={len(codes)}"


def check_ckan(path: str, months: list[str]) -> str:
    doc = json.load(open(path, encoding="utf-8"))
    if not doc.get("success"):
        fail("CKAN response not successful")
    res = doc["result"]
    if res.get("name") != "dados_hidrologicos_ho" or res.get("license_id") != "cc-by":
        fail(f"CKAN package {res.get('name')!r} license {res.get('license_id')!r}")
    urls = {r.get("url", "") for r in res.get("resources", [])}
    base = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/dados_hidrologicos_ho/DADOS_HIDROLOGICOS_HO_"
    missing = [m for m in months if base + m + ".parquet" not in urls]
    if missing:
        fail(f"CKAN no longer lists parquet months {missing}")
    return f"license_id=cc-by months_listed={len(months)} metadata_modified={res.get('metadata_modified')}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["parquet", "csv", "dictionary", "ckan"])
    ap.add_argument("--month", default="")
    ap.add_argument("--months-file", default="", help="sources.tsv (ckan check)")
    ap.add_argument("path")
    a = ap.parse_args()
    if a.kind == "parquet":
        detail = check_parquet(a.path, a.month)
    elif a.kind == "csv":
        detail = check_csv(a.path, a.month)
    elif a.kind == "dictionary":
        detail = check_dictionary(a.path)
    else:
        months = [line.split("\t")[1] for line in open(a.months_file, encoding="utf-8")
                  if line.startswith("parquet\t")]
        detail = check_ckan(a.path, months)
    size, md5, sha = ons_hidro.file_digests(a.path)
    print(f"bytes={size} md5={md5} sha256={sha} {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
