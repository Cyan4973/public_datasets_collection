#!/usr/bin/env python3
"""FMCSA MCMIS Company Census File (az4n-8mr2) -> per-mileage-year uint32 MCS150_MILEAGE samples.

Subcommands (download.sh does all network I/O with curl and calls the first
five to validate what it fetched):
  check-view     validate the Socrata view metadata JSON (view id, FMCSA
                 publisher, Common Core Rights=public, column types) and print
                 rowsUpdatedAt
  parse-count    parse a SoQL aggregate JSON [{"n": "...", "nm": "..."}] and
                 print "n nm"
  parse-groups   parse the census-wide $group=mcs150_mileage_year table, write
                 a TSV of per-year counts plus the excluded-group totals, and
                 print "year n" lines for the kept years
  validate-page  validate one keyset CSV page and print "rows nonnull last_key"
  year-summary   write <year>/year_summary.json after a year's pages and
                 counts are validated
  build          emit one little-endian uint32 sample per mileage year
                 (USDOT-number order) plus the sample index and ingest stats
  verify         re-derive every sample with an independent byte-level parser
                 (no csv module) and check samples, index, recorded server
                 counts, degeneracy and the manifest

Policy shared by build and verify (kept identical on purpose):
  - years kept: mcs150_mileage_year exactly equal to the 4-character strings
    '2000'..'2025' (server-side string equality; every other value of this
    text field - null, '0', '1', '1000', '201', '9999', pre-2000 years and
    the in-progress 2026 - is excluded and counted in year_groups.tsv)
  - each page has the exact header "dot_number","mcs150_mileage"; each data
    row has exactly two fields; dot_number matches ^[1-9][0-9]{0,9}$ and
    strictly increases (as an integer) across the year's pages
  - empty mcs150_mileage -> skipped, counted (null_skipped)
  - non-empty mcs150_mileage that is not ^[0-9]+$ -> skipped, counted
    (malformed_skipped; none at authoring time; > 100 in a year is fatal)
  - mcs150_mileage >= 2**32 -> skipped, counted (over_u32_skipped; 12 rows
    across all 26 years at authoring time, e.g. 9,537,210,400; > 0.1% of a
    year is fatal)
  - 0 and 1 are kept as filed (genuine form entries); no other clipping
  - only mcs150_mileage is emitted; dot_number is used for order/paging only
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

DATASET_ID = "fmcsa_company_census_mcs150_annual_mileage_u32"
SERIES_ID = "mcs150_mileage_u32"
VIEW_ID = "az4n-8mr2"
YEARS = list(range(2000, 2026))
HEADER = ["dot_number", "mcs150_mileage"]
HEADER_B = b'"dot_number","mcs150_mileage"'
KEY_RE = re.compile(r"^[1-9][0-9]{0,9}$")
MILE_RE = re.compile(r"^[0-9]+$")
# verify-side byte regex: "KEY",  or  "KEY","<anything without quotes>"
ROW_RE_B = re.compile(rb'^"([1-9][0-9]{0,9})",(?:"([^"]*)")?$')
DIGITS_RE_B = re.compile(rb"^[0-9]+$")
U32_LIMIT = 1 << 32
MAX_MALFORMED_PER_YEAR = 100
MAX_OVER_U32_SHARE = 0.001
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
    if doc.get("id") != VIEW_ID:
        fatal(f"unexpected view id {doc.get('id')!r}")
    cc = ((doc.get("metadata") or {}).get("custom_fields") or {}).get("Common Core 3") or {}
    if cc.get("Rights") != "public" or cc.get("Publisher") != "Federal Motor Carrier Safety Administration":
        fatal(f"Common Core rights/publisher changed: {cc!r}")
    lic = doc.get("licenseId")
    if lic not in (None, "", "PUBLIC_DOMAIN", "USGOV_WORKS", "CC0_10"):
        fatal(f"view now declares a license that needs review: licenseId={lic!r}")
    cols = {c.get("fieldName"): c.get("dataTypeName") for c in doc.get("columns", [])}
    for name, typ in (("dot_number", "number"), ("mcs150_mileage", "text"), ("mcs150_mileage_year", "text")):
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
        nm = int(row["nm"])
    except (KeyError, ValueError, TypeError):
        fatal(f"unexpected aggregate row: {row}")
    if n <= 0 or nm < 0 or nm > n:
        fatal(f"implausible counts n={n} nm={nm}")
    print(n, nm)


def cmd_parse_groups(args) -> None:
    doc = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if not isinstance(doc, list) or len(doc) < 30:
        fatal(f"unexpected group response: {str(doc)[:200]}")
    kept = {str(y): 0 for y in YEARS}
    excluded = collections.Counter()
    total = 0
    for r in doc:
        try:
            n = int(r["n"])
        except (KeyError, ValueError, TypeError):
            fatal(f"bad group row {r}")
        total += n
        y = r.get("y")
        if y in kept:
            kept[y] = n
        elif y is None:
            excluded["null"] += n
        elif y == "2026":
            excluded["2026_in_progress"] += n
        elif re.fullmatch(r"(19[0-9]{2})", y):
            excluded["pre_2000_year"] += n
        elif y == "0":
            excluded["zero"] += n
        else:
            excluded["malformed_other"] += n
    for y, n in kept.items():
        if n < 10_000:
            fatal(f"group table: year {y} has only {n} rows")
    lines = ["group\trows"]
    lines += [f"{y}\t{kept[y]}" for y in sorted(kept)]
    lines += [f"excluded:{k}\t{v}" for k, v in sorted(excluded.items())]
    lines += [f"total_kept\t{sum(kept.values())}", f"total_excluded\t{sum(excluded.values())}",
              f"total_table\t{total}", f"distinct_groups\t{len(doc)}"]
    Path(args.out).write_text("\n".join(lines) + "\n")
    for y in sorted(kept):
        print(y, kept[y])


def cmd_validate_page(args) -> None:
    path = Path(args.file)
    after = int(args.after)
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
            key, mile = rec
            if not KEY_RE.match(key):
                fatal(f"{path.name}: bad dot_number {key!r}")
            k = int(key)
            if k <= last:
                fatal(f"{path.name}: dot_number {k} not after {last} (keyset order broken)")
            if mile != "":
                nonnull += 1
            last = k
            rows += 1
    if rows > args.limit:
        fatal(f"{path.name}: {rows} rows exceeds page limit {args.limit}")
    print(rows, nonnull, last if rows else after)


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
        "server_count_mileage": args.server_nm,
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
    if not (s["server_count_mileage"] == s["fetched_nonnull"] and s["server_count_rows"] == s["fetched_rows"]):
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


def check_skip_limits(year: int, rows: int, malformed: int, over: int, who: str) -> None:
    if malformed > MAX_MALFORMED_PER_YEAR:
        fatal(f"{who} year {year}: {malformed} malformed mileage cells (> {MAX_MALFORMED_PER_YEAR})")
    if over > MAX_OVER_U32_SHARE * rows:
        fatal(f"{who} year {year}: {over} mileage values >= 2^32 (> {MAX_OVER_U32_SHARE:.1%} of {rows})")


# --------------------------------------------------------------------------
# build-side parser (csv.reader)
# --------------------------------------------------------------------------
def parse_year_csv(pages: list[Path], year: int):
    values = array("I")
    st = {"year": year, "pages": len(pages), "rows_total": 0, "null_skipped": 0,
          "malformed_skipped": 0, "over_u32_skipped": 0, "over_u32_values": []}
    last = 0
    for p in pages:
        with p.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh)
            if next(reader, None) != HEADER:
                fatal(f"{p}: unexpected header")
            for rec in reader:
                if len(rec) != 2:
                    fatal(f"{p}: row with {len(rec)} fields")
                key, mile = rec
                if not KEY_RE.match(key):
                    fatal(f"{p}: bad dot_number {key!r}")
                k = int(key)
                if k <= last:
                    fatal(f"{p}: dot_number {k} out of order after {last}")
                last = k
                st["rows_total"] += 1
                if mile == "":
                    st["null_skipped"] += 1
                    continue
                if not MILE_RE.match(mile):
                    st["malformed_skipped"] += 1
                    continue
                v = int(mile)
                if v >= U32_LIMIT:
                    st["over_u32_skipped"] += 1
                    st["over_u32_values"].append(v)
                    continue
                values.append(v)
    return values, st


def to_le_bytes(values: array) -> bytes:
    a = array("I", values)
    if a.itemsize != 4:
        fatal("array('I') is not 4 bytes on this platform")
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def degeneracy(values, year: int) -> tuple[int, float, int]:
    if len(values) < MIN_VALUES_PER_YEAR:
        fatal(f"year {year}: only {len(values)} values (< {MIN_VALUES_PER_YEAR})")
    c = collections.Counter(values)
    distinct = len(c)
    mode_val, mode_n = c.most_common(1)[0]
    mode_share = mode_n / len(values)
    if distinct < MIN_DISTINCT:
        fatal(f"year {year}: only {distinct} distinct values")
    if mode_share >= MAX_MODE_SHARE:
        fatal(f"year {year}: one value ({mode_val}) fills {mode_share:.1%}")
    return distinct, mode_share, mode_val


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
    if not (downloads / "year_groups.tsv").is_file():
        fatal("missing year_groups.tsv; run download.sh")
    rows_out, all_stats = [], []
    for year in YEARS:
        s = load_summary(downloads, year)
        pages = check_pages_against_summary(downloads / str(year), s)
        values, st = parse_year_csv(pages, year)
        nonnull = st["rows_total"] - st["null_skipped"]
        if st["rows_total"] != s["server_count_rows"] or nonnull != s["server_count_mileage"]:
            fatal(f"year {year}: parsed rows={st['rows_total']} nonnull={nonnull} vs recorded "
                  f"count(*)={s['server_count_rows']} count(mcs150_mileage)={s['server_count_mileage']}")
        check_skip_limits(year, st["rows_total"], st["malformed_skipped"], st["over_u32_skipped"], "build")
        distinct, mode_share, mode_val = degeneracy(values, year)
        raw = to_le_bytes(values)
        out = out_dir / f"{year}.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, out)
        zeros = values.count(0)
        ones = values.count(1)
        st.update({"values": len(values), "distinct": distinct, "mode_value": mode_val,
                   "mode_share": round(mode_share, 6), "zero_count": zeros, "one_count": ones,
                   "server_count_rows": s["server_count_rows"], "server_count_mileage": s["server_count_mileage"],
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
            "mileage_year": year,
            "census_rows": st["rows_total"],
            "null_skipped": st["null_skipped"],
            "malformed_skipped": st["malformed_skipped"],
            "over_u32_skipped": st["over_u32_skipped"],
            "zero_count": zeros,
            "one_count": ones,
            "min": min(values),
            "max": max(values),
            "distinct": distinct,
            "mode_value": mode_val,
            "mode_share": round(mode_share, 6),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "rows_updated_at": s["rows_updated_at_after"],
            "fetched_utc": s["fetched_utc"],
        }
        rows_out.append(row)
        log(f"year={year} rows={st['rows_total']} values={len(values)} null={st['null_skipped']} "
            f"malformed={st['malformed_skipped']} over_u32={st['over_u32_skipped']} zeros={zeros} ones={ones} "
            f"min={row['min']} max={row['max']} distinct={distinct} mode={mode_val}@{mode_share:.4f} bytes={len(raw)}")
    with index_path.open("w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps({"dataset_id": DATASET_ID, "years": all_stats,
                                      "year_groups_tsv": (downloads / "year_groups.tsv").read_text()},
                                     indent=2) + "\n")
    log(f"build summary samples={len(rows_out)} values={sum(r['value_count'] for r in rows_out)} "
        f"bytes={sum(r['sample_size_bytes'] for r in rows_out)}")


# --------------------------------------------------------------------------
# verify-side parser (bytes + regex, no csv module)
# --------------------------------------------------------------------------
def parse_year_bytes(pages: list[Path]):
    vals: list[int] = []
    rows = nulls = malformed = over = 0
    last = 0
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
            k = int(m.group(1))
            if k <= last:
                fatal(f"verify: {p}: dot_number order broken at {k}")
            last = k
            cell = m.group(2)
            if cell is None or cell == b"":
                nulls += 1
                continue
            if not DIGITS_RE_B.match(cell):
                malformed += 1
                continue
            v = int(cell)
            if v >= U32_LIMIT:
                over += 1
                continue
            vals.append(v)
    return vals, rows, nulls, malformed, over


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    if not index_path.is_file():
        fatal(f"missing index {index_path}")
    index = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_year = {r["mileage_year"]: r for r in index}
    if sorted(by_year) != YEARS or len(index) != len(YEARS):
        fatal(f"index years {sorted(by_year)} != {YEARS[0]}..{YEARS[-1]}")
    groups = {}
    for line in (downloads / "year_groups.tsv").read_text().splitlines()[1:]:
        k, v = line.split("\t")
        groups[k] = int(v)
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
        if groups.get(str(year)) != s["server_count_rows"]:
            fatal(f"verify year {year}: recorded group count {groups.get(str(year))} != per-year count {s['server_count_rows']}")
        pages = check_pages_against_summary(downloads / str(year), s)
        vals, rows, nulls, malformed, over = parse_year_bytes(pages)
        if rows != s["server_count_rows"] or rows - nulls != s["server_count_mileage"]:
            fatal(f"verify year {year}: rows={rows} nonnull={rows - nulls} vs recorded server counts "
                  f"{s['server_count_rows']}/{s['server_count_mileage']}")
        if rows - nulls - malformed - over != len(vals):
            fatal(f"verify year {year}: skip accounting broken")
        check_skip_limits(year, rows, malformed, over, "verify")
        if (nulls, malformed, over, rows) != (r["null_skipped"], r["malformed_skipped"], r["over_u32_skipped"], r["census_rows"]):
            fatal(f"verify year {year}: skip counters differ from index")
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
        distinct, mode_share, mode_val = degeneracy(stored, year)
        if distinct != r["distinct"] or mode_val != r["mode_value"]:
            fatal(f"verify year {year}: distinct/mode mismatch with index")
        if stored.count(0) != r["zero_count"] or stored.count(1) != r["one_count"]:
            fatal(f"verify year {year}: zero/one counts mismatch with index")
        log(f"verify year={year} values={len(vals)} null={nulls} malformed={malformed} over_u32={over} "
            f"min={r['min']} max={r['max']} distinct={distinct} mode={mode_val}@{mode_share:.4f} ok")
        total_bytes += len(raw)
        total_values += len(vals)
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.glob("*.bin"))
    if on_disk != sorted(f"{y}.bin" for y in YEARS):
        fatal(f"unexpected sample files on disk: {on_disk}")
    man = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in man.get("series", []) if s.get("role") == "primary"]
    if len(series) != 1 or series[0].get("id") != SERIES_ID:
        fatal(f"manifest must declare exactly one primary series {SERIES_ID}")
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
    a = sub.add_parser("parse-groups"); a.add_argument("--file", required=True); a.add_argument("--out", required=True)
    a.set_defaults(fn=cmd_parse_groups)
    a = sub.add_parser("validate-page")
    a.add_argument("--file", required=True); a.add_argument("--after", default="0")
    a.add_argument("--limit", type=int, required=True); a.set_defaults(fn=cmd_validate_page)
    a = sub.add_parser("year-summary")
    for k in ("year_dir", "where", "fetched_utc"):
        a.add_argument("--" + k.replace("_", "-"), dest=k, required=True)
    for k in ("year", "rua_before", "rua_after", "server_n", "server_nm", "fetched_rows", "fetched_nonnull", "attempt"):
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
