#!/usr/bin/env python3
"""OMIE curva_pbc_uof helper: listing check, payload validation and build.

Pure standard library. Subcommands:
  check-list --listing HTML --sources TSV
  validate   --file ZIP --bytes N --ym YYYYMM [--sha256 HEX]
  build      --data-root DIR --sources TSV

Source format (one zip per month, one member per auction day,
curva_pbc_uof_YYYYMMDD.<revision>): ';'-separated text, CRLF line ends,
a preamble (issuer line with the auction date, blank line), one header line,
then one row per bid block:
  period;date;country;unit;side;energy;price;offered/matched[;typology];
Two header variants occur in the hourly-MTU window:
  V8: Hora;Fecha;Pais;Unidad;Tipo Oferta;Energia Compra/Venta;Precio Compra/Venta;Ofertada (O)/Casada (C);
  V9: Periodo;Fecha;Pais;Unidad;Tipo Oferta;Potencia Compra/Venta;Precio Compra/Venta;Ofertada (O)/Casada (C);Tipologia de Oferta;
Columns 0..7 carry the same semantics in both. Text encoding is latin-1 in
original files and UTF-8 in the files OMIE republished in Dec 2026; only the
accented header words differ, all numeric fields are ASCII.
"""
import argparse
import calendar
import collections
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import unicodedata
import zipfile

DATASET_ID = "omie_mibel_dayahead_offer_curve_price_centi_i32"
SERIES_ID = "offer_price_centi_i32"
PRICE_FLOOR = -50000   # -500.00 EUR/MWh (SDAC harmonised minimum)
PRICE_CAP = 400000     # 4000.00 EUR/MWh (SDAC harmonised maximum clearing price)
ERA_MIN_HIGH = 300000  # every month must reach 3000.00 (the dominant bid ceiling); rejects the
                       # old 180.30 EUR/MWh regime. 3999.00 (2024-02-27) and 4000.00 (2024-07/12) occur.
MEMBER_RE = re.compile(r"^curva_pbc_uof_(\d{8})\.(\d+)$")
PRICE_RE = re.compile(r"^(-?)(\d{1,3}(?:\.\d{3})+|\d+),(\d{2})$")
ZERO_FORMS = {"0", "-0"}   # original-format files write an exact zero as '0'
COUNTRIES = {"ES", "PT", "MI"}
HEADER_V8 = ["hora", "fecha", "pais", "unidad", "tipo oferta", "energia compra/venta",
             "precio compra/venta", "ofertada (o)/casada (c)"]
HEADER_V9 = ["periodo", "fecha", "pais", "unidad", "tipo oferta", "potencia compra/venta",
             "precio compra/venta", "ofertada (o)/casada (c)", "tipologia de oferta"]
LISTING_ROW_RE = re.compile(
    r'<td data-val="(curva_pbc_uof_(\d{6})\.zip)">.*?</td>\s*<td data-val="(\d+)">', re.S)


class FormatError(ValueError):
    pass


def fold(text):
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).strip().lower()


def decode_member(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def parse_price(text):
    """Spanish-formatted EUR/MWh with exactly two decimals -> integer cents."""
    m = PRICE_RE.match(text)
    if m:
        value = int(m.group(2).replace(".", "") + m.group(3))
        return -value if m.group(1) else value
    if text in ZERO_FORMS:
        return 0
    raise FormatError(f"price {text!r} is not an exact 2-decimal value")


def last_sunday(year, month):
    day = dt.date(year, month, calendar.monthrange(year, month)[1])
    while day.weekday() != 6:
        day -= dt.timedelta(days=1)
    return day


def expected_periods(day):
    if day == last_sunday(day.year, 3):
        return 23
    if day == last_sunday(day.year, 10):
        return 25
    return 24


def split_fields(line):
    fields = [f.strip() for f in line.rstrip("\r").split(";")]
    if fields and fields[-1] == "":
        fields.pop()
    return fields


def parse_member(raw, day):
    """Return the offered-row prices of one auction-day member, in file order."""
    text = decode_member(raw)
    lines = text.split("\n")
    header_at = None
    for i, line in enumerate(lines[:20]):
        first = fold(line.split(";", 1)[0])
        if first in ("hora", "periodo"):
            header_at = i
            break
    if header_at is None:
        raise FormatError("header line (Hora;/Periodo;) not found in the first 20 lines")
    preamble = " ".join(lines[:header_at])
    want_date = day.strftime("%d/%m/%Y")
    if want_date not in preamble or "mercado diario" not in fold(preamble):
        raise FormatError(f"preamble does not name 'Mercado diario' and {want_date}: {preamble[:160]!r}")
    header = [fold(h) for h in split_fields(lines[header_at])]
    if header == HEADER_V8:
        variant = "V8"
    elif header == HEADER_V9:
        variant = "V9"
    else:
        raise FormatError(f"unexpected header {header}")
    ncol = len(header)
    values = []
    sides = collections.Counter()
    offered_periods = set()
    all_periods = set()
    per_period_sides = collections.defaultdict(set)
    ladder_violations = 0
    prev_key = None
    prev_val = None
    matched_rows = 0
    for lineno, line in enumerate(lines[header_at + 1:], header_at + 2):
        fields = split_fields(line)
        if not any(fields):
            continue
        if len(fields) != ncol:
            raise FormatError(f"line {lineno}: {len(fields)} fields, header has {ncol}: {line[:120]!r}")
        period_s, date_s, country, unit, side, _energy, price_s, status = fields[:8]
        if not period_s.isdigit():
            raise FormatError(f"line {lineno}: period {period_s!r}")
        if date_s != want_date:
            raise FormatError(f"line {lineno}: date {date_s!r} != {want_date}")
        if country not in COUNTRIES:
            raise FormatError(f"line {lineno}: country {country!r}")
        if side not in ("C", "V"):
            raise FormatError(f"line {lineno}: side {side!r}")
        if not unit:
            raise FormatError(f"line {lineno}: empty unit")
        period = int(period_s)
        all_periods.add(period)
        if status == "C":
            matched_rows += 1
            prev_key = None
            continue
        if status != "O":
            raise FormatError(f"line {lineno}: offered/matched flag {status!r}")
        value = parse_price(price_s)
        if not PRICE_FLOOR <= value <= PRICE_CAP:
            raise FormatError(f"line {lineno}: price {value} cents outside [{PRICE_FLOOR},{PRICE_CAP}]")
        key = (period, side)
        if key == prev_key:
            if (side == "C" and value > prev_val) or (side == "V" and value < prev_val):
                ladder_violations += 1
        prev_key, prev_val = key, value
        values.append(value)
        sides[side] += 1
        offered_periods.add(period)
        per_period_sides[period].add(side)
    n_periods = expected_periods(day)
    if offered_periods != set(range(1, n_periods + 1)):
        raise FormatError(f"offered periods {sorted(offered_periods)[:3]}..{sorted(offered_periods)[-3:]} "
                          f"({len(offered_periods)}) != 1..{n_periods} (hourly MTU)")
    if not all_periods <= offered_periods:
        raise FormatError("matched rows reference periods without offers")
    missing_side = [p for p in offered_periods if per_period_sides[p] != {"C", "V"}]
    if missing_side:
        raise FormatError(f"periods without both buy and sell offers: {missing_side[:5]}")
    return {
        "values": values,
        "variant": variant,
        "periods": n_periods,
        "buy_offer_rows": sides["C"],
        "sell_offer_rows": sides["V"],
        "matched_rows_skipped": matched_rows,
        "ladder_order_violations": ladder_violations,
    }


def select_members(zf, ym):
    """Map each auction date of month ym to its highest-revision member."""
    year, month = int(ym[:4]), int(ym[4:])
    best = {}
    for name in zf.namelist():
        m = MEMBER_RE.match(name)
        if not m:
            raise FormatError(f"unexpected zip member {name!r}")
        day = dt.datetime.strptime(m.group(1), "%Y%m%d").date()
        if (day.year, day.month) != (year, month):
            raise FormatError(f"member {name} outside month {ym}")
        rev = int(m.group(2))
        if day not in best or rev > best[day][0]:
            best[day] = (rev, name)
    want = {dt.date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1)}
    if set(best) != want:
        raise FormatError(f"{ym}: {len(best)} auction dates, expected {len(want)}; missing {sorted(want - set(best))[:5]}")
    return [(day, best[day][1], len(zf.namelist())) for day in sorted(best)]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def validate_zip(path, size, ym, sha=None):
    actual = os.path.getsize(path)
    if actual != size:
        raise FormatError(f"{path}: {actual} bytes, pinned {size}")
    digest = sha256_file(path)
    if sha and digest != sha:
        raise FormatError(f"{path}: sha256 {digest} != pinned {sha}")
    with zipfile.ZipFile(path) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise FormatError(f"{path}: corrupt member {bad}")
        chosen = select_members(zf, ym)
        lo, hi, n_values, variants, revised = None, None, 0, collections.Counter(), []
        for day, name, _ in chosen:
            info = parse_member(zf.read(name), day)
            v = info["values"]
            lo = min(v) if lo is None else min(lo, min(v))
            hi = max(v) if hi is None else max(hi, max(v))
            n_values += len(v)
            variants[info["variant"]] += 1
            if not name.endswith(".1"):
                revised.append(name)
    if hi < ERA_MIN_HIGH:
        raise FormatError(f"{ym}: offered prices peak at {hi} cents < {ERA_MIN_HIGH} (limit regime changed?)")
    return {"ym": ym, "sha256": digest, "days": len(chosen), "offered_values": n_values,
            "min": lo, "max": hi, "header_variants": dict(variants), "revised_members_used": revised}


def cmd_check_list(args):
    html = open(args.listing, encoding="utf-8", errors="replace").read()
    listed = {m.group(1): int(m.group(3)) for m in LISTING_ROW_RE.finditer(html)}
    if len(listed) < 21:
        print(f"listing parse found only {len(listed)} zip rows; page layout changed?", file=sys.stderr)
        return 1
    bad = 0
    for row in read_sources(args.sources):
        got = listed.get(row["file_name"])
        if got != int(row["bytes"]):
            print(f"{row['file_name']}: listed size {got}, pinned {row['bytes']}", file=sys.stderr)
            bad += 1
    print(f"listing rows={len(listed)} pinned_mismatches={bad}")
    return 1 if bad else 0


def cmd_validate(args):
    try:
        info = validate_zip(args.file, args.bytes, args.ym, (args.sha256 if args.sha256 not in ("", "-") else None))
    except (FormatError, zipfile.BadZipFile, OSError) as exc:
        print(f"INVALID {args.file}: {exc}")
        return 1
    print(json.dumps(info, sort_keys=True))
    return 0


def recorded_sums(download_dir):
    path = os.path.join(download_dir, "SHA256SUMS")
    sums = {}
    if os.path.isfile(path):
        for line in open(path, encoding="utf-8"):
            parts = line.split()
            if len(parts) == 2:
                sums[parts[1].lstrip("*")] = parts[0]
    return sums


def cmd_build(args):
    root = args.data_root
    download_dir = os.path.join(root, "downloads", DATASET_ID)
    zip_dir = os.path.join(download_dir, "monthly")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filtered_dir = os.path.join(root, "filtered", DATASET_ID)
    sums = recorded_sums(download_dir)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered_dir, exist_ok=True)
    rows, seen_hashes = [], {}
    totals = collections.Counter()
    global_counts = collections.Counter()
    for src in read_sources(args.sources):
        path = os.path.join(zip_dir, src["file_name"])
        if not os.path.isfile(path):
            raise SystemExit(f"FATAL: missing {path}; run download.sh")
        if os.path.getsize(path) != int(src["bytes"]):
            raise SystemExit(f"FATAL: {path} size != pinned {src['bytes']}")
        digest = sha256_file(path)
        pinned = src.get("sha256", "-")
        want = (pinned if pinned != "-" else "") or sums.get(src["file_name"])
        if not want or digest != want:
            raise SystemExit(f"FATAL: {path} sha256 {digest} != pinned/recorded {want}")
        with zipfile.ZipFile(path) as zf:
            for day, name, _ in select_members(zf, src["year_month"]):
                info = parse_member(zf.read(name), day)
                values = info["values"]
                n = len(values)
                counts = collections.Counter(values)
                top_value, top_count = counts.most_common(1)[0]
                if n < 1000:
                    raise SystemExit(f"FATAL: {day} has only {n} offered values")
                if len(counts) < 2:
                    raise SystemExit(f"FATAL: {day} sample is constant")
                if top_count / n >= 0.8:
                    raise SystemExit(f"FATAL: {day} value {top_value} fills {top_count / n:.1%} of the sample")
                payload = struct.pack(f"<{n}i", *values)
                h = hashlib.sha256(payload).hexdigest()
                if h in seen_hashes:
                    raise SystemExit(f"FATAL: {day} sample is byte-identical to {seen_hashes[h]}")
                seen_hashes[h] = day.isoformat()
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{day.strftime('%Y%m%d')}.bin"
                with open(os.path.join(root, rel), "wb") as fh:
                    fh.write(payload)
                outside16 = sum(c for v, c in counts.items() if v < -32768 or v > 32767)
                rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "int",
                    "bit_width": 32,
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": 4 * n,
                    "value_count": n,
                    "auction_date": day.isoformat(),
                    "source_zip": src["file_name"],
                    "source_member": name,
                    "header_variant": info["variant"],
                    "periods": info["periods"],
                    "buy_offer_rows": info["buy_offer_rows"],
                    "sell_offer_rows": info["sell_offer_rows"],
                    "matched_rows_skipped": info["matched_rows_skipped"],
                    "ladder_order_violations": info["ladder_order_violations"],
                    "min": min(values),
                    "max": max(values),
                    "distinct_values": len(counts),
                    "top_value": top_value,
                    "top_value_fraction": round(top_count / n, 6),
                    "fraction_outside_int16": round(outside16 / n, 6),
                    "sha256": h,
                })
                totals["values"] += n
                totals["bytes"] += 4 * n
                totals["outside_int16"] += outside16
                totals["ladder_order_violations"] += info["ladder_order_violations"]
                totals[f"variant_{info['variant']}"] += 1
                if not name.endswith(".1"):
                    totals["revised_members_used"] += 1
                global_counts.update(counts)
        print(f"{src['year_month']}: cumulative samples={len(rows)} values={totals['values']}", flush=True)
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    values_sorted = sorted(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": totals["values"],
        "total_size_bytes": totals["bytes"],
        "median_values": values_sorted[len(values_sorted) // 2],
        "min_values": values_sorted[0],
        "max_values": values_sorted[-1],
        "global_min": min(global_counts),
        "global_max": max(global_counts),
        "global_distinct_values": len(global_counts),
        "fraction_outside_int16": round(totals["outside_int16"] / totals["values"], 6),
        "fraction_outside_u16": round(sum(c for v, c in global_counts.items() if v < 0 or v > 65535) / totals["values"], 6),
        "top_values": global_counts.most_common(10),
        "ladder_order_violations": totals["ladder_order_violations"],
        "header_variant_days": {k[8:]: v for k, v in totals.items() if k.startswith("variant_")},
        "revised_members_used": totals["revised_members_used"],
    }
    with open(os.path.join(filtered_dir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps(summary, sort_keys=True))
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-list")
    p.add_argument("--listing", required=True)
    p.add_argument("--sources", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--bytes", type=int, required=True)
    p.add_argument("--ym", required=True)
    p.add_argument("--sha256", default="")
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--sources", required=True)
    args = ap.parse_args()
    try:
        return {"check-list": cmd_check_list, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)
    except FormatError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
