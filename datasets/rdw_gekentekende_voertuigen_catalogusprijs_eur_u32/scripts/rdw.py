#!/usr/bin/env python3
"""RDW 'Gekentekende voertuigen' (m9d7-ebf2) -> per-year uint32 catalogusprijs samples.

Subcommands (download.sh calls the first four; it does all network I/O itself):
  check-view     validate the Socrata view metadata JSON (name, Public Domain
                 license, rowsUpdatedAt) and print rowsUpdatedAt
  parse-count    parse a SoQL aggregate JSON [{"n": "...", "np": "..."}] and
                 print "n np"
  validate-page  validate one keyset CSV page and print "rows nonnull last_key"
  year-summary   write <year>/year_summary.json after a year's pages and counts
                 are validated
  build          emit one little-endian uint32 sample per first-admission year
                 (kenteken order) plus the sample index and ingest stats
  verify         re-derive every sample with an independent byte-level parser
                 (no csv module) and check samples, index, recorded server
                 counts, and the manifest

Policy shared by build and verify (kept identical on purpose):
  - each page has the exact header "kenteken","catalogusprijs"; each data row
    has exactly two fields; kenteken matches ^[A-Z0-9]{1,10}$ and strictly
    increases across the year's pages (keyset order); a repeated kenteken is
    dropped and counted (dedupe on kenteken), more than 0 repeats with a
    different price is fatal
  - an empty catalogusprijs cell (register has no catalog price) is skipped
    and counted; a non-empty cell must match ^[0-9]+$ and be < 2**32, else
    fatal (the server reports 0 non-integer values)
  - values are kept as-is: no clipping of implausible register values
    (1, 40, 55 EUR ... 9.7 M EUR); per-year min/max are recorded
  - the number of non-empty values per year must equal the server
    count(catalogusprijs) recorded by download.sh for the same $where, and the
    number of rows must equal the recorded count(*)
  - only catalogusprijs is emitted; kenteken is used for ordering only
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import re
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "rdw_gekentekende_voertuigen_catalogusprijs_eur_u32"
SERIES_ID = "catalogusprijs_eur_u32"
YEARS = list(range(2005, 2026))
HEADER = ["kenteken", "catalogusprijs"]
HEADER_B = b'"kenteken","catalogusprijs"'
KEY_RE = re.compile(r"^[A-Z0-9]{1,10}$")
PRICE_RE = re.compile(r"^[0-9]+$")
# verify-side byte regex: "KEY",  or  "KEY","123"
ROW_RE_B = re.compile(rb'^"([A-Z0-9]{1,10})",(?:"([0-9]+)")?$')
U32_LIMIT = 1 << 32
MIN_VALUES_PER_YEAR = 10_000
MIN_DISTINCT = 1_000
MAX_MODE_SHARE = 0.5


def log(msg: str) -> None:
    print(msg, flush=True)


def fatal(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def page_files(year_dir: Path) -> list[Path]:
    pages = sorted(year_dir.glob("page_*.csv"))
    for i, p in enumerate(pages, 1):
        if p.name != f"page_{i:05d}.csv":
            fatal(f"non-contiguous page numbering in {year_dir}: {p.name}")
    return pages


# --------------------------------------------------------------------------
# download-side helpers
# --------------------------------------------------------------------------
def cmd_check_view(args) -> None:
    doc = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if doc.get("id") != "m9d7-ebf2":
        fatal(f"unexpected view id {doc.get('id')!r}")
    lic = doc.get("license") or {}
    if doc.get("licenseId") != "PUBLIC_DOMAIN" or lic.get("name") != "Public Domain":
        fatal(f"license changed: licenseId={doc.get('licenseId')!r} license={lic!r}")
    cols = {c.get("fieldName"): c.get("dataTypeName") for c in doc.get("columns", [])}
    for name, typ in (("kenteken", "text"), ("catalogusprijs", "number"),
                      ("voertuigsoort", "text"), ("datum_eerste_toelating_dt", "calendar_date")):
        if cols.get(name) != typ:
            fatal(f"column {name} missing or retyped: {cols.get(name)!r}")
    rua = doc.get("rowsUpdatedAt")
    if not isinstance(rua, int) or rua <= 0:
        fatal(f"bad rowsUpdatedAt {rua!r}")
    print(rua)


def cmd_parse_count(args) -> None:
    doc = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if not isinstance(doc, list) or len(doc) != 1:
        fatal(f"unexpected aggregate response: {str(doc)[:200]}")
    row = doc[0]
    try:
        n = int(row["n"])
        np_ = int(row["np"])
    except (KeyError, ValueError, TypeError):
        fatal(f"unexpected aggregate row: {row}")
    if n <= 0 or np_ < 0 or np_ > n:
        fatal(f"implausible counts n={n} np={np_}")
    print(n, np_)


def cmd_validate_page(args) -> None:
    path = Path(args.file)
    after = args.after
    rows = nonnull = 0
    last = after
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header != HEADER:
            fatal(f"{path.name}: unexpected header {header!r}")
        for rec in reader:
            if len(rec) != 2:
                fatal(f"{path.name}: row with {len(rec)} fields: {rec!r}")
            key, price = rec
            if not KEY_RE.match(key):
                fatal(f"{path.name}: bad kenteken {key!r}")
            if key <= last:
                fatal(f"{path.name}: kenteken {key!r} not after {last!r} (keyset order broken)")
            if price != "":
                if not PRICE_RE.match(price) or int(price) >= U32_LIMIT:
                    fatal(f"{path.name}: bad catalogusprijs {price!r} for {key}")
                nonnull += 1
            last = key
            rows += 1
    if rows > args.limit:
        fatal(f"{path.name}: {rows} rows exceeds page limit {args.limit}")
    print(rows, nonnull, last if rows else "")


def cmd_year_summary(args) -> None:
    year_dir = Path(args.year_dir)
    pages = page_files(year_dir)
    summary = {
        "dataset_id": DATASET_ID,
        "year": args.year,
        "where": args.where,
        "fetched_utc": args.fetched_utc,
        "rows_updated_at_before": args.rua_before,
        "rows_updated_at_after": args.rua_after,
        "server_count_rows": args.server_n,
        "server_count_catalogusprijs": args.server_np,
        "fetched_rows": args.fetched_rows,
        "fetched_nonnull": args.fetched_nonnull,
        "attempt": args.attempt,
        "pages": [
            {"file": p.name, "size_bytes": p.stat().st_size, "sha256": sha256_file(p)}
            for p in pages
        ],
    }
    out = year_dir / "year_summary.json"
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(summary, indent=1) + "\n")
    os.replace(tmp, out)
    print(f"year_summary year={args.year} pages={len(pages)} rows={args.fetched_rows} nonnull={args.fetched_nonnull}")


def load_summary(downloads: Path, year: int) -> dict:
    p = downloads / str(year) / "year_summary.json"
    if not p.is_file():
        fatal(f"missing {p}; run download.sh")
    s = json.loads(p.read_text())
    if s.get("year") != year:
        fatal(f"{p}: year mismatch")
    if not (s["server_count_catalogusprijs"] == s["fetched_nonnull"]
            and s["server_count_rows"] == s["fetched_rows"]):
        fatal(f"{p}: recorded counts disagree: {s}")
    return s


def check_pages_against_summary(year_dir: Path, s: dict) -> list[Path]:
    pages = page_files(year_dir)
    rec = s["pages"]
    if [p.name for p in pages] != [r["file"] for r in rec]:
        fatal(f"{year_dir}: page list differs from year_summary.json")
    for p, r in zip(pages, rec):
        if p.stat().st_size != r["size_bytes"] or sha256_file(p) != r["sha256"]:
            fatal(f"{p}: size/sha256 differs from year_summary.json")
    return pages


# --------------------------------------------------------------------------
# build-side parser (csv.reader)
# --------------------------------------------------------------------------
def parse_year_csv(pages: list[Path], year: int):
    values = array("I")
    st = {"year": year, "pages": len(pages), "rows_total": 0, "null_skipped": 0, "duplicate_kenteken_dropped": 0}
    seen: dict[str, str] = {}
    last = ""
    for p in pages:
        with p.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh)
            if next(reader, None) != HEADER:
                fatal(f"{p}: unexpected header")
            for rec in reader:
                if len(rec) != 2:
                    fatal(f"{p}: row with {len(rec)} fields")
                key, price = rec
                if not KEY_RE.match(key):
                    fatal(f"{p}: bad kenteken {key!r}")
                st["rows_total"] += 1
                if key in seen:
                    if seen[key] != price:
                        fatal(f"{p}: kenteken {key} repeated with a different price")
                    st["duplicate_kenteken_dropped"] += 1
                    continue
                if key <= last:
                    fatal(f"{p}: kenteken {key!r} out of order after {last!r}")
                seen[key] = price
                last = key
                if price == "":
                    st["null_skipped"] += 1
                    continue
                if not PRICE_RE.match(price):
                    fatal(f"{p}: bad catalogusprijs {price!r}")
                v = int(price)
                if v >= U32_LIMIT:
                    fatal(f"{p}: catalogusprijs {v} exceeds uint32")
                values.append(v)
    return values, st


def to_le_bytes(values: array) -> bytes:
    a = array("I", values)
    if a.itemsize != 4:
        fatal("array('I') is not 4 bytes on this platform")
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def degeneracy(values, year: int) -> tuple[int, float]:
    if len(values) < MIN_VALUES_PER_YEAR:
        fatal(f"year {year}: only {len(values)} values (< {MIN_VALUES_PER_YEAR})")
    c = collections.Counter(values)
    distinct = len(c)
    mode_share = c.most_common(1)[0][1] / len(values)
    if distinct < MIN_DISTINCT:
        fatal(f"year {year}: only {distinct} distinct values")
    if mode_share >= MAX_MODE_SHARE:
        fatal(f"year {year}: one value fills {mode_share:.1%}")
    return distinct, mode_share


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for d in (out_dir, index_path.parent, stats_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows_out, all_stats = [], []
    for year in YEARS:
        s = load_summary(downloads, year)
        pages = check_pages_against_summary(downloads / str(year), s)
        values, st = parse_year_csv(pages, year)
        kept_rows = st["rows_total"] - st["duplicate_kenteken_dropped"]
        if kept_rows != s["server_count_rows"] or len(values) != s["server_count_catalogusprijs"]:
            fatal(f"year {year}: parsed rows={kept_rows} values={len(values)} vs recorded "
                  f"count(*)={s['server_count_rows']} count(catalogusprijs)={s['server_count_catalogusprijs']}")
        distinct, mode_share = degeneracy(values, year)
        raw = to_le_bytes(values)
        out = out_dir / f"{year}.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, out)
        st.update({"values": len(values), "distinct": distinct, "mode_share": round(mode_share, 6),
                   "server_count_rows": s["server_count_rows"],
                   "server_count_catalogusprijs": s["server_count_catalogusprijs"],
                   "fetched_utc": s["fetched_utc"], "rows_updated_at": s["rows_updated_at_after"]})
        all_stats.append(st)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": len(values),
            "first_admission_year": year,
            "register_rows": kept_rows,
            "null_skipped": st["null_skipped"],
            "min": min(values),
            "max": max(values),
            "distinct": distinct,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "rows_updated_at": s["rows_updated_at_after"],
            "fetched_utc": s["fetched_utc"],
        }
        rows_out.append(row)
        log(f"year={year} rows={kept_rows} values={len(values)} null_skipped={st['null_skipped']} "
            f"dups={st['duplicate_kenteken_dropped']} min={row['min']} max={row['max']} distinct={distinct} "
            f"mode_share={mode_share:.4f} bytes={len(raw)}")
    with index_path.open("w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps({"dataset_id": DATASET_ID, "years": all_stats}, indent=2) + "\n")
    log(f"build summary samples={len(rows_out)} values={sum(r['value_count'] for r in rows_out)} "
        f"bytes={sum(r['sample_size_bytes'] for r in rows_out)}")


# --------------------------------------------------------------------------
# verify-side parser (bytes + regex, no csv module)
# --------------------------------------------------------------------------
def parse_year_bytes(pages: list[Path]):
    vals: list[int] = []
    rows = nulls = dups = 0
    seen: set[bytes] = set()
    for p in pages:
        data = p.read_bytes()
        lines = data.split(b"\n")
        if lines and lines[-1] == b"":
            lines.pop()
        if not lines or lines[0].rstrip(b"\r") != HEADER_B:
            fatal(f"verify: {p}: bad header")
        for line in lines[1:]:
            m = ROW_RE_B.match(line.rstrip(b"\r"))
            if not m:
                fatal(f"verify: {p}: unparseable row {line[:80]!r}")
            rows += 1
            key = m.group(1)
            if key in seen:
                dups += 1
                continue
            seen.add(key)
            if m.group(2) is None:
                nulls += 1
                continue
            v = int(m.group(2))
            if v >= U32_LIMIT:
                fatal(f"verify: {p}: value {v} exceeds uint32")
            vals.append(v)
    return vals, rows - dups, nulls


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    if not index_path.is_file():
        fatal(f"missing index {index_path}")
    index = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_year = {r["first_admission_year"]: r for r in index}
    if sorted(by_year) != YEARS or len(index) != len(YEARS):
        fatal(f"index years {sorted(by_year)} != {YEARS[0]}..{YEARS[-1]}")
    required = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count")
    total_bytes = total_values = 0
    for year in YEARS:
        r = by_year[year]
        for k in required:
            if k not in r:
                fatal(f"index row {year} lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 32, "little", 4):
            fatal(f"index row {year} has wrong type fields")
        s = load_summary(downloads, year)
        pages = check_pages_against_summary(downloads / str(year), s)
        vals, rows, nulls = parse_year_bytes(pages)
        if rows != s["server_count_rows"] or len(vals) != s["server_count_catalogusprijs"]:
            fatal(f"verify year {year}: rows={rows} values={len(vals)} vs recorded server counts "
                  f"{s['server_count_rows']}/{s['server_count_catalogusprijs']}")
        if nulls != rows - len(vals):
            fatal(f"verify year {year}: null accounting broken")
        sample = data_root / r["sample_path"]
        raw = sample.read_bytes()
        expect = b"".join(v.to_bytes(4, "little") for v in vals)
        if raw != expect:
            fatal(f"verify year {year}: sample bytes differ from independent re-derivation")
        if len(raw) != r["sample_size_bytes"] or len(vals) != r["value_count"] or len(raw) != 4 * len(vals):
            fatal(f"verify year {year}: size/count mismatch with index")
        if hashlib.sha256(raw).hexdigest() != r["sha256"]:
            fatal(f"verify year {year}: sha256 mismatch with index")
        stored = array("I")
        stored.frombytes(raw)
        if sys.byteorder != "little":
            stored.byteswap()
        if min(stored) != r["min"] or max(stored) != r["max"]:
            fatal(f"verify year {year}: min/max mismatch with index")
        if nulls != r["null_skipped"]:
            fatal(f"verify year {year}: null_skipped mismatch with index")
        distinct, mode_share = degeneracy(stored, year)
        if distinct != r["distinct"]:
            fatal(f"verify year {year}: distinct mismatch with index")
        log(f"verify year={year} values={len(vals)} nulls={nulls} min={r['min']} max={r['max']} "
            f"distinct={distinct} mode_share={mode_share:.4f} ok")
        total_bytes += len(raw)
        total_values += len(vals)
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.glob("*.bin"))
    if on_disk != sorted(f"{y}.bin" for y in YEARS):
        fatal(f"unexpected sample files on disk: {on_disk}")
    man = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in man.get("series", []) if s.get("role") == "primary"]
    if len(series) != 1 or series[0].get("id") != SERIES_ID:
        fatal("manifest must declare exactly one primary series catalogusprijs_eur_u32")
    ms = series[0]
    if ms.get("sample_count") != len(YEARS) or ms.get("total_size_bytes") != total_bytes:
        fatal(f"manifest sample_count/total_size_bytes {ms.get('sample_count')}/{ms.get('total_size_bytes')} "
              f"!= realized {len(YEARS)}/{total_bytes}")
    log(f"verify summary samples={len(YEARS)} values={total_values} bytes={total_bytes} OK")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check-view"); a.add_argument("--file", required=True); a.set_defaults(fn=cmd_check_view)
    a = sub.add_parser("parse-count"); a.add_argument("--file", required=True); a.set_defaults(fn=cmd_parse_count)
    a = sub.add_parser("validate-page")
    a.add_argument("--file", required=True); a.add_argument("--after", default="")
    a.add_argument("--limit", type=int, required=True); a.set_defaults(fn=cmd_validate_page)
    a = sub.add_parser("year-summary")
    for k in ("year_dir", "where", "fetched_utc"):
        a.add_argument("--" + k.replace("_", "-"), dest=k, required=True)
    for k in ("year", "rua_before", "rua_after", "server_n", "server_np", "fetched_rows", "fetched_nonnull", "attempt"):
        a.add_argument("--" + k.replace("_", "-"), dest=k, type=int, required=True)
    a.set_defaults(fn=cmd_year_summary)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        a = sub.add_parser(name)
        a.add_argument("--downloads", required=True); a.add_argument("--data-root", required=True)
        if name == "verify":
            a.add_argument("--manifest", required=True)
        a.set_defaults(fn=fn)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
