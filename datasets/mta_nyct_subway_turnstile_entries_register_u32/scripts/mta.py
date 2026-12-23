#!/usr/bin/env python3
"""MTA NYCT Subway Turnstile Usage Data (data.ny.gov, 2014-2022) ->
one little-endian uint32 ENTRIES-register sample per Saturday-to-Friday
weekly turnstile audit report.

download.sh and discover.sh do all network I/O with curl; this script only
parses what curl fetched.

Subcommands
  candidates    (discover.sh) list every Saturday of 2014-02..2022-12 with the
                yearly view whose date span holds the whole week and whether
                all 7 audit dates have rows
  write-weeks   (discover.sh) write weeks.tsv from discover.sh decisions
  check-view    validate one yearly view metadata JSON against weeks.tsv pins
  check-stats   compare a server aggregate JSON (count, count(entries), min,
                max, sum) with the pinned week row; exit 1 on mismatch
  check-nodup   check a duplicate-key ($having count(*)>1) JSON is []
  validate-page validate one entries CSV page; print "rows"
  week-summary  check a week's pages against the pinned week row (rows, min,
                max, sum) and write <week>/week_summary.json
  build         emit samples + index from local pages only (csv module)
  verify        independent byte-level re-derivation (no csv module) plus
                index, pins, degeneracy and manifest checks

Policy shared by build and verify (kept identical on purpose):
  - one sample per pinned week (weeks.tsv), audit dates week_start ..
    week_start+6, rows in the order c_a, unit, scp, date, time,
    description (2014: desc), :id as returned by the SODA query
  - every page has the exact header "entries" and every row is one quoted
    unsigned decimal integer; empty cells, signs, decimals or exponents are
    fatal (none exist in the pinned weeks: count(entries) == count(*))
  - 0 <= value < 2**32 or fatal; values are stored unchanged (no
    de-cumulation, no dedup, RECOVR AUD rows kept in place)
  - per-week row count, min, max and sum must equal the server aggregates
    pinned in weeks.tsv
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import hashlib
import json
import re
import sys
from array import array
from pathlib import Path

DATASET_ID = "mta_nyct_subway_turnstile_entries_register_u32"
SERIES_ID = "entries_u32"
VIEWS = {
    2014: "i55r-43gk", 2015: "ug6q-shqc", 2016: "ekwu-khcy", 2017: "v5y5-mwpb",
    2018: "bjcb-yee3", 2019: "xfn5-qji9", 2020: "py8k-a8wg", 2021: "uu7b-3kff",
    2022: "k7j9-jnct",
}
# rowsUpdatedAt of each (static, retired) view at authoring time 2026-12-23
ROWS_UPDATED_AT = {
    "i55r-43gk": 1425181810, "ug6q-shqc": 1451995736, "ekwu-khcy": 1483362494,
    "v5y5-mwpb": 1514202254, "bjcb-yee3": 1546371670, "xfn5-qji9": 1577705406,
    "py8k-a8wg": 1615233199, "uu7b-3kff": 1683554379, "k7j9-jnct": 1683576425,
}
FIRST_MONTH = (2014, 2)
LAST_MONTH = (2022, 12)
PAGE_LIMIT = 50000
U32_LIMIT = 1 << 32
HEADER_B = b'"entries"'
ROW_RE_B = re.compile(rb'^"(0|[1-9][0-9]{0,9})"$')
WEEK_FIELDS = ["week_start", "week_end_excl", "year", "view_id", "desc_col",
               "rows", "entries_nonnull", "entries_min", "entries_max",
               "entries_sum", "skipped_saturdays"]
MIN_VALUES = 100_000
MIN_DISTINCT = 10_000
MAX_MODE_SHARE = 0.25


def log(msg: str) -> None:
    print(msg, flush=True)


def fatal(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_weeks(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    if not lines or lines[0].split("\t") != WEEK_FIELDS:
        fatal(f"{path}: unexpected header")
    out = []
    for ln in lines[1:]:
        f = ln.split("\t")
        if len(f) != len(WEEK_FIELDS):
            fatal(f"{path}: bad row {ln!r}")
        r = dict(zip(WEEK_FIELDS, f))
        for k in ("year", "rows", "entries_nonnull", "entries_min", "entries_max", "entries_sum"):
            r[k] = int(r[k])
        out.append(r)
    starts = [r["week_start"] for r in out]
    if starts != sorted(starts) or len(set(starts)) != len(starts):
        fatal("weeks.tsv week_start not strictly increasing")
    for r in out:
        s = dt.date.fromisoformat(r["week_start"])
        if s.weekday() != 5 or dt.date.fromisoformat(r["week_end_excl"]) != s + dt.timedelta(7):
            fatal(f"weeks.tsv: {r['week_start']} is not a Saturday-to-Friday week")
        if VIEWS.get(r["year"]) != r["view_id"]:
            fatal(f"weeks.tsv: {r['week_start']} view mismatch")
        if r["rows"] != r["entries_nonnull"]:
            fatal(f"weeks.tsv: {r['week_start']} has null entries")
    return out


def week_row(weeks_path: Path, week: str) -> dict:
    for r in load_weeks(weeks_path):
        if r["week_start"] == week:
            return r
    fatal(f"week {week} not in {weeks_path}")


# ----------------------------------------------------------------- discovery
def cmd_candidates(args) -> None:
    d = Path(args.dates_dir)
    spans, present = {}, {}
    for y, v in VIEWS.items():
        rows = json.loads((d / f"dates_{v}.json").read_text())
        ds = {r["date"][:10]: int(r["n"]) for r in rows}
        spans[v] = (min(ds), max(ds))
        present[v] = {k for k, n in ds.items() if n > 0}
    y, m = FIRST_MONTH
    while (y, m) <= LAST_MONTH:
        day = dt.date(y, m, 1)
        while day.month == m:
            if day.weekday() == 5:
                end = day + dt.timedelta(6)
                view = next((v for v, (a, b) in spans.items()
                             if a <= day.isoformat() and end.isoformat() <= b), "")
                ok = 0
                if view:
                    ok = int(all((day + dt.timedelta(i)).isoformat() in present[view] for i in range(7)))
                year = next((yy for yy, vv in VIEWS.items() if vv == view), 0)
                dcol = "`desc`" if year == 2014 else "description"
                print(f"{y:04d}-{m:02d}\t{day.isoformat()}\t{view or 'none'}\t{dcol}\t{ok}")
            day += dt.timedelta(1)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def cmd_write_weeks(args) -> None:
    d = Path(args.scratch)
    by_month = collections.OrderedDict()
    for ln in (d / "checked.tsv").read_text().splitlines():
        month, sat, view, status = ln.split("\t")
        by_month.setdefault(month, []).append((sat, view, status))
    out = ["\t".join(WEEK_FIELDS)]
    for month, items in by_month.items():
        skipped = []
        for sat, view, status in items:
            if status != "selected":
                skipped.append(f"{sat}:{status}")
                continue
            st = json.loads((d / f"stats_{sat}.json").read_text())[0]
            year = next(yy for yy, vv in VIEWS.items() if vv == view)
            end = (dt.date.fromisoformat(sat) + dt.timedelta(7)).isoformat()
            dcol = "`desc`" if year == 2014 else "description"
            sm = st["s"]
            if not re.fullmatch(r"[0-9]+", sm):
                fatal(f"non-integer sum {sm!r} for {sat}")
            out.append("\t".join(map(str, [sat, end, year, view, dcol, st["n"], st["ne"],
                                           st["mn"], st["mx"], sm, ",".join(skipped) or "-"])))
            break
    Path(args.out).write_text("\n".join(out) + "\n")


# ------------------------------------------------------------ download checks
def cmd_check_view(args) -> None:
    v = json.loads(Path(args.file).read_text())
    vid = args.view
    if v.get("id") != vid:
        fatal(f"view id {v.get('id')} != {vid}")
    year = next(y for y, vv in VIEWS.items() if vv == vid)
    if v.get("name") != f"MTA Subway Turnstile Usage Data: {year}":
        fatal(f"{vid}: unexpected name {v.get('name')!r}")
    if v.get("attribution") != "Metropolitan Transportation Authority":
        fatal(f"{vid}: unexpected attribution {v.get('attribution')!r}")
    lic = v.get("licenseId") or (v.get("license") or {}).get("name")
    if lic and re.search(r"NC|ND|noncommercial|no deriv|proprietary", str(lic), re.I):
        fatal(f"{vid}: restrictive license field appeared: {lic!r}")
    if int(v.get("rowsUpdatedAt") or 0) != ROWS_UPDATED_AT[vid]:
        fatal(f"{vid}: rowsUpdatedAt {v.get('rowsUpdatedAt')} != pinned {ROWS_UPDATED_AT[vid]} (static view changed)")
    cols = {c["fieldName"]: c["dataTypeName"] for c in v.get("columns", [])}
    want = {"c_a": "text", "unit": "text", "scp": "text", "date": "calendar_date",
            "time": "text", "entries": "number", "exits": "number",
            ("desc" if year == 2014 else "description"): "text"}
    for k, t in want.items():
        if cols.get(k) != t:
            fatal(f"{vid}: column {k} type {cols.get(k)!r} != {t!r}")
    print(f"{vid} ok name={v['name']!r} rowsUpdatedAt={v['rowsUpdatedAt']} license={lic!r}")


def cmd_check_stats(args) -> None:
    r = week_row(Path(args.weeks), args.week)
    try:
        st = json.loads(Path(args.file).read_text())[0]
        got = (int(st["n"]), int(st["ne"]), int(st["mn"]), int(st["mx"]), int(st["s"]))
    except Exception as exc:  # noqa: BLE001
        fatal(f"{args.week}: unparsable server aggregate: {exc}")
    want = (r["rows"], r["entries_nonnull"], r["entries_min"], r["entries_max"], r["entries_sum"])
    if got != want:
        fatal(f"{args.week}: server aggregate {got} != pinned {want}")
    print(f"{args.week} server aggregates match pins rows={got[0]} sum={got[4]}")


def cmd_check_nodup(args) -> None:
    d = json.loads(Path(args.file).read_text())
    if d != []:
        fatal(f"{args.week}: duplicate audit keys present: {str(d)[:200]}")
    print(f"{args.week} no duplicate (c_a,unit,scp,date,time,description) keys")


def cmd_validate_page(args) -> None:
    data = Path(args.file).read_bytes()
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    if not lines or lines[0] != HEADER_B:
        fatal(f"{args.file}: header {lines[0][:80] if lines else b''!r} != {HEADER_B!r}")
    n = 0
    for ln in lines[1:]:
        m = ROW_RE_B.match(ln)
        if not m:
            fatal(f"{args.file}: malformed row {ln[:80]!r}")
        if int(m.group(1)) >= U32_LIMIT:
            fatal(f"{args.file}: value {m.group(1)!r} >= 2^32")
        n += 1
    if n > args.limit:
        fatal(f"{args.file}: {n} rows > limit {args.limit}")
    print(n)


def page_files(week_dir: Path) -> list[Path]:
    return sorted(week_dir.glob("page_*.csv"))


def cmd_week_summary(args) -> None:
    wd = Path(args.week_dir)
    r = week_row(Path(args.weeks), args.week)
    pages = page_files(wd)
    vals = parse_week_csv(pages, args.week)
    n, mn, mx, sm = len(vals), min(vals), max(vals), sum(vals)
    if (n, mn, mx, sm) != (r["rows"], r["entries_min"], r["entries_max"], r["entries_sum"]):
        fatal(f"{args.week}: fetched (rows,min,max,sum)={(n, mn, mx, sm)} != pinned "
              f"{(r['rows'], r['entries_min'], r['entries_max'], r['entries_sum'])}")
    for i, p in enumerate(pages):
        if p.name != f"page_{i + 1:05d}.csv":
            fatal(f"{args.week}: page sequence gap at {p.name}")
    summary = {
        "week_start": args.week, "view_id": r["view_id"], "fetched_utc": args.fetched_utc,
        "rows": n, "entries_min": mn, "entries_max": mx, "entries_sum": sm,
        "pages": [{"name": p.name, "size_bytes": p.stat().st_size, "sha256": sha256_file(p)} for p in pages],
    }
    tmp = wd / "week_summary.json.part"
    tmp.write_text(json.dumps(summary, indent=1) + "\n")
    tmp.rename(wd / "week_summary.json")
    print(f"{args.week} ok rows={n} min={mn} max={mx} sum={sm} pages={len(pages)}")


# --------------------------------------------------------------------- build
def parse_week_csv(pages: list[Path], week: str) -> array:
    vals = array("I")
    for p in pages:
        with open(p, newline="") as fh:
            rd = csv.reader(fh)
            hdr = next(rd, None)
            if hdr != ["entries"]:
                fatal(f"{p}: header {hdr!r}")
            for row in rd:
                if len(row) != 1 or not row[0] or not row[0].isascii() or not row[0].isdigit():
                    fatal(f"{week} {p.name}: non-integer entries cell {row!r}")
                v = int(row[0])
                if not 0 <= v < U32_LIMIT:
                    fatal(f"{week} {p.name}: value {v} outside uint32")
                vals.append(v)
    return vals


def to_le_bytes(values: array) -> bytes:
    if sys.byteorder == "big":
        values = array("I", values)
        values.byteswap()
    return values.tobytes()


def stats(values) -> dict:
    cnt = collections.Counter(values)
    mode_v, mode_n = cnt.most_common(1)[0]
    n = len(values)
    deltas_small = sum(1 for a, b in zip(values, values[1:]) if 0 <= b - a < 2000)
    return {
        "value_count": n, "min": min(values), "max": max(values), "distinct": len(cnt),
        "mode_value": mode_v, "mode_share": round(mode_n / n, 6),
        "zero_count": cnt.get(0, 0),
        "share_ge_2p16": round(sum(1 for v in values if v >= 1 << 16) / n, 6),
        "share_ge_2p24": round(sum(1 for v in values if v >= 1 << 24) / n, 6),
        "share_small_forward_delta": round(deltas_small / max(1, n - 1), 6),
    }


def check_degenerate(st: dict, week: str) -> None:
    if st["value_count"] < MIN_VALUES:
        fatal(f"{week}: only {st['value_count']} values")
    if st["distinct"] < MIN_DISTINCT:
        fatal(f"{week}: only {st['distinct']} distinct values")
    if st["mode_share"] >= MAX_MODE_SHARE:
        fatal(f"{week}: value {st['mode_value']} fills {st['mode_share']:.2%}")


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    weeks = load_weeks(Path(args.weeks))
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    filt = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_path.parent, filt):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows_out, all_stats, total = [], {}, 0
    for r in weeks:
        wk = r["week_start"]
        wd = downloads / wk
        sfile = wd / "week_summary.json"
        if not sfile.is_file():
            fatal(f"{wk}: missing {sfile} (run download.sh)")
        s = json.loads(sfile.read_text())
        pages = page_files(wd)
        if [p.name for p in pages] != [p["name"] for p in s["pages"]]:
            fatal(f"{wk}: page set differs from week_summary.json")
        for p, ps in zip(pages, s["pages"]):
            if p.stat().st_size != ps["size_bytes"] or sha256_file(p) != ps["sha256"]:
                fatal(f"{wk}: {p.name} changed since download")
        vals = parse_week_csv(pages, wk)
        if (len(vals), sum(vals)) != (r["rows"], r["entries_sum"]):
            fatal(f"{wk}: parsed rows/sum differ from pins")
        st = stats(vals)
        if (st["min"], st["max"]) != (r["entries_min"], r["entries_max"]):
            fatal(f"{wk}: min/max differ from pins")
        check_degenerate(st, wk)
        blob = to_le_bytes(vals)
        out = out_dir / f"{wk}.bin"
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(blob)
        tmp.rename(out)
        total += len(blob)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(blob),
            "value_count": len(vals), "min": st["min"], "max": st["max"],
            "distinct_values": st["distinct"], "sha256": hashlib.sha256(blob).hexdigest(),
            "week_start": wk, "week_end_excl": r["week_end_excl"], "source_view": r["view_id"],
            "natural_record_kind": "weekly_turnstile_audit_report",
        }
        rows_out.append(row)
        all_stats[wk] = st
        log(f"{wk} view={r['view_id']} values={len(vals)} min={st['min']} max={st['max']} "
            f"distinct={st['distinct']} mode_share={st['mode_share']} >=2^16={st['share_ge_2p16']} "
            f">=2^24={st['share_ge_2p24']} small_fwd_delta={st['share_small_forward_delta']}")
    with open(index_path.with_suffix(".jsonl.part"), "w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    index_path.with_suffix(".jsonl.part").rename(index_path)
    (filt / "ingest_stats.json").write_text(json.dumps({"dataset_id": DATASET_ID, "weeks": all_stats}, indent=1) + "\n")
    vc = sorted(x["value_count"] for x in rows_out)
    log(f"build summary: samples={len(rows_out)} total_bytes={total} values={sum(vc)} "
        f"median_values={vc[len(vc) // 2]} min_values={vc[0]} max_values={vc[-1]}")


# -------------------------------------------------------------------- verify
def parse_week_bytes(pages: list[Path]) -> array:
    """Independent parser: raw bytes + regex, no csv module."""
    vals = array("I")
    for p in pages:
        data = p.read_bytes()
        if not data.endswith(b"\n"):
            fatal(f"{p}: missing trailing newline")
        lines = data[:-1].split(b"\n")
        if lines[0] != HEADER_B:
            fatal(f"{p}: bad header")
        for ln in lines[1:]:
            m = ROW_RE_B.match(ln)
            if not m:
                fatal(f"{p}: malformed row {ln[:60]!r}")
            v = int(m.group(1))
            if v >= U32_LIMIT:
                fatal(f"{p}: value >= 2^32")
            vals.append(v)
    return vals


def manifest_totals(path: Path) -> tuple[int, int]:
    import tomllib
    m = tomllib.loads(path.read_text())
    if m.get("dataset_id") != DATASET_ID:
        fatal("manifest dataset_id mismatch")
    prim = [s for s in m["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fatal("manifest must declare exactly one primary series entries_u32")
    s = prim[0]
    for k, want in (("numeric_kind", "uint"), ("bit_width", 32), ("endianness", "little")):
        if s.get(k) != want:
            fatal(f"manifest series {k}={s.get(k)!r} != {want!r}")
    return int(s["sample_count"]), int(s["total_size_bytes"])


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    weeks = load_weeks(Path(args.weeks))
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx = [json.loads(ln) for ln in index_path.read_text().splitlines() if ln.strip()]
    by_path = {r["sample_path"]: r for r in idx}
    if len(by_path) != len(idx) or len(idx) != len(weeks):
        fatal(f"index has {len(idx)} rows for {len(weeks)} pinned weeks")
    on_disk = sorted(p.name for p in out_dir.glob("*"))
    if on_disk != sorted(f"{r['week_start']}.bin" for r in weeks):
        fatal("sample files on disk differ from pinned weeks")
    total, values_total, first_vals = 0, 0, set()
    for r in weeks:
        wk = r["week_start"]
        pages = page_files(downloads / wk)
        s = json.loads((downloads / wk / "week_summary.json").read_text())
        if [p.name for p in pages] != [p["name"] for p in s["pages"]]:
            fatal(f"{wk}: page set differs from week_summary.json")
        for p, ps in zip(pages, s["pages"]):
            if sha256_file(p) != ps["sha256"]:
                fatal(f"{wk}: {p.name} sha256 changed since download")
        vals = parse_week_bytes(pages)
        if len(vals) != r["rows"] or sum(vals) != r["entries_sum"] \
                or min(vals) != r["entries_min"] or max(vals) != r["entries_max"]:
            fatal(f"{wk}: re-derived values disagree with pinned server aggregates")
        expect = to_le_bytes(vals)
        sp = out_dir / f"{wk}.bin"
        blob = sp.read_bytes()
        if blob != expect:
            fatal(f"{wk}: sample bytes differ from independent re-derivation")
        stored = array("I")
        stored.frombytes(blob)
        if sys.byteorder == "big":
            stored.byteswap()
        st = stats(stored)
        check_degenerate(st, wk)
        rel = str(sp.relative_to(data_root))
        row = by_path.get(rel)
        if row is None:
            fatal(f"{wk}: index row missing for {rel}")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(blob), "value_count": len(stored),
                "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
                "sha256": hashlib.sha256(blob).hexdigest(), "week_start": wk,
                "source_view": r["view_id"]}
        for k, v in want.items():
            if row.get(k) != v:
                fatal(f"{wk}: index {k}={row.get(k)!r} != {v!r}")
        first_vals.add(hashlib.sha256(blob).hexdigest())
        total += len(blob)
        values_total += len(stored)
        log(f"verified {wk} values={len(stored)} distinct={st['distinct']} mode_share={st['mode_share']}")
    if len(first_vals) != len(weeks):
        fatal("two weekly samples are byte-identical")
    sc, tb = manifest_totals(Path(args.manifest))
    if (sc, tb) != (len(weeks), total):
        fatal(f"manifest sample_count/total_size_bytes {(sc, tb)} != realized {(len(weeks), total)}")
    vc = sorted(r["value_count"] for r in idx)
    log(f"verify summary: samples={len(weeks)} total_bytes={total} values={values_total} median_values={vc[len(vc) // 2]}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("candidates"); p.add_argument("--dates-dir", required=True); p.set_defaults(fn=cmd_candidates)
    p = sub.add_parser("write-weeks"); p.add_argument("--scratch", required=True); p.add_argument("--out", required=True); p.set_defaults(fn=cmd_write_weeks)
    p = sub.add_parser("check-view"); p.add_argument("--file", required=True); p.add_argument("--view", required=True); p.set_defaults(fn=cmd_check_view)
    for name, fn in (("check-stats", cmd_check_stats), ("check-nodup", cmd_check_nodup)):
        p = sub.add_parser(name); p.add_argument("--file", required=True); p.add_argument("--week", required=True)
        p.add_argument("--weeks", required=False); p.set_defaults(fn=fn)
    p = sub.add_parser("validate-page"); p.add_argument("--file", required=True); p.add_argument("--limit", type=int, required=True); p.set_defaults(fn=cmd_validate_page)
    p = sub.add_parser("week-summary"); p.add_argument("--week-dir", required=True); p.add_argument("--week", required=True)
    p.add_argument("--weeks", required=True); p.add_argument("--fetched-utc", required=True); p.set_defaults(fn=cmd_week_summary)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name); p.add_argument("--downloads", required=True); p.add_argument("--data-root", required=True)
        p.add_argument("--weeks", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
