#!/usr/bin/env python3
"""OMIE continuous intraday (MIC / SIDC-XBID) trades helper.

Pure standard library. Subcommands:
  check-list --listing HTML --sources TSV
  validate   --file ZIP --bytes N --ym YYYYMM [--sha256 HEX]
  build      --data-root DIR --sources TSV

Source format (one zip per month, one member per trading day,
trades_YYYYMMDD.<version>): ';'-separated latin-1 text, CRLF, every row
ending with ';'. Line 1 is a title row
  'OMIE - Mercado de electricidad;Fecha Emisión :DD/MM/YYYY - HH:MM;;DD/MM/YYYY;Transacciones realizadas en XBID;;;;'
line 2 is blank, line 3 the header
  Fecha;Contrato;Agente compra;Unidad compra;Zona compra;Agente venta;Unidad venta;Zona venta;Precio;Cantidad;Momento casación;
then one row per executed trade, and a final all-empty row ';;;;;;;;;;;'.
Contrato is 'YYYYMMDD HH:MM-YYYYMMDD HH:MM' (delivery interval, local time).
Precio is EUR/MWh with exactly two decimals, decimal comma, '.' thousands
separator ('-1.975,21'), and zero written as a bare '0'.

Only Precio is emitted. Agent/unit/zone codes and quantities are never written.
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

DATASET_ID = "omie_mic_continuous_intraday_trade_price_centi_i16"
SERIES_ID = "trade_price_centi_i16"
ERA_START = dt.date(2025, 3, 19)   # first trading day whose file holds only quarter-hour contracts
ERA_END = dt.date(2026, 8, 31)     # last day of the last complete published month (202609 zip stops at 09-21 upstream)
I16_MIN, I16_MAX = -32768, 32767
SIDC_LIMIT = 999900                # +-9999.00 EUR/MWh SIDC harmonised price limits (cents)
MAX_EXCLUDED_FRACTION = 0.05       # screener rule: more than ~5 % excluded days => int16 framing is biased
MIN_COVERAGE = 0.95                # share of era calendar days that must have a source file
MEMBER_RE = re.compile(r"^trades_(\d{8})\.(\d+)$")
PRICE_RE = re.compile(r"^(-?)(\d{1,3}(?:\.\d{3})+|\d+),(\d{2})$")
CONTRACT_RE = re.compile(r"^(\d{8}) (\d\d):(\d\d)[AB]?-(\d{8}) (\d\d):(\d\d)[AB]?$")  # A/B = repeated DST fall-back hour
HEADER = ["fecha", "contrato", "agente compra", "unidad compra", "zona compra", "agente venta",
          "unidad venta", "zona venta", "precio", "cantidad", "momento casacion"]
LISTING_ROW_RE = re.compile(r'<td data-val="(trades_(\d{6})\.zip)">.*?</td>\s*<td data-val="(\d+)">', re.S)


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
    """Spanish-formatted EUR/MWh with exactly two decimals (or bare '0') -> integer cents."""
    m = PRICE_RE.match(text)
    if m:
        value = int(m.group(2).replace(".", "") + m.group(3))
        return -value if m.group(1) else value
    if text in ("0", "-0"):
        return 0
    raise FormatError(f"price {text!r} is not an exact 2-decimal value")


def split_fields(line):
    fields = [f.strip() for f in line.rstrip("\r").split(";")]
    if fields and fields[-1] == "":
        fields.pop()
    return fields


def classify_contract(text, day):
    """Return 'qh' for a quarter-hour delivery contract, 'hourly' for a 60-min one, else raise.

    Delivery start must be the trading day or the next day. A quarter-hour
    contract starts on a quarter boundary and ends 15 minutes later on the
    wall clock modulo the hour (DST transition contracts such as
    '01:45-03:00' on the spring-forward day therefore count as QH). On the
    fall-back day the repeated hour is labelled '02:00A'..'02:45A' then
    '02:00B'..'02:45B' (e.g. '02:45A-02:00B'); the suffix is ignored for the
    duration check."""
    m = CONTRACT_RE.match(text)
    if not m:
        raise FormatError(f"contract {text!r} not 'YYYYMMDD HH:MM[AB]-YYYYMMDD HH:MM[AB]'")
    d0 = dt.datetime.strptime(m.group(1), "%Y%m%d").date()
    d1 = dt.datetime.strptime(m.group(4), "%Y%m%d").date()
    if d0 not in (day, day + dt.timedelta(days=1)):
        raise FormatError(f"contract {text!r} delivers outside trading day {day} / next day")
    h0, m0, h1, m1 = int(m.group(2)), int(m.group(3)), int(m.group(5)), int(m.group(6))
    dur = (h1 * 60 + m1) - (h0 * 60 + m0) + 1440 * (d1 - d0).days
    if m0 in (0, 15, 30, 45) and m1 == (m0 + 15) % 60 and -45 <= dur <= 75:
        return "qh", d0
    if m0 == 0 and m1 == 0 and dur == 60:
        return "hourly", d0
    raise FormatError(f"contract {text!r}: unrecognised product duration {dur} min")


def parse_member(raw, day, strict_contracts=True):
    """Return the prices (cents, file order) and per-day facts of one trading-day member."""
    text = decode_member(raw)
    lines = text.split("\n")
    if len(lines) < 4:
        raise FormatError("member shorter than the title/header block")
    want_date = day.strftime("%d/%m/%Y")
    title = lines[0]
    if "xbid" not in fold(title) or want_date not in title:
        raise FormatError(f"title row does not name XBID and {want_date}: {title[:160]!r}")
    if any(split_fields(lines[1])):
        raise FormatError(f"line 2 is not blank: {lines[1][:80]!r}")
    header = [fold(h) for h in split_fields(lines[2])]
    if header != HEADER:
        raise FormatError(f"unexpected header {header}")
    values = []
    kinds = collections.Counter()
    delivery = collections.Counter()
    contracts = set()
    switches, prev_contract = 0, None
    bad_contracts = collections.Counter()
    for lineno, line in enumerate(lines[3:], 4):
        fields = split_fields(line)
        if not any(fields):
            continue
        if len(fields) != len(HEADER):
            raise FormatError(f"line {lineno}: {len(fields)} fields: {line[:120]!r}")
        if fields[0] != want_date:
            raise FormatError(f"line {lineno}: Fecha {fields[0]!r} != {want_date}")
        if not fields[9]:
            raise FormatError(f"line {lineno}: empty Cantidad")
        value = parse_price(fields[8])
        if not -SIDC_LIMIT <= value <= SIDC_LIMIT:
            raise FormatError(f"line {lineno}: price {value} cents outside SIDC limits")
        try:
            kind, d0 = classify_contract(fields[1], day)
        except FormatError:
            if strict_contracts:
                raise
            bad_contracts[fields[1]] += 1
            kind, d0 = "unrecognised", None
        kinds[kind] += 1
        if d0 is not None:
            delivery["same_day" if d0 == day else "next_day"] += 1
        contracts.add(fields[1])
        if prev_contract is not None and fields[1] != prev_contract:
            switches += 1
        prev_contract = fields[1]
        values.append(value)
    if not values:
        raise FormatError("member has no trade rows")
    return {"values": values, "kinds": dict(kinds), "delivery": dict(delivery),
            "contracts": len(contracts), "contract_switches": switches,
            "unrecognised_contracts": dict(bad_contracts.most_common(5))}


def select_members(zf, ym):
    """Map each trading day of month ym present in the zip to its highest-version member."""
    year, month = int(ym[:4]), int(ym[4:])
    best = {}
    versions = collections.Counter()
    for name in zf.namelist():
        m = MEMBER_RE.match(name)
        if not m:
            raise FormatError(f"unexpected zip member {name!r}")
        day = dt.datetime.strptime(m.group(1), "%Y%m%d").date()
        if (day.year, day.month) != (year, month):
            raise FormatError(f"member {name} outside month {ym}")
        rev = int(m.group(2))
        versions[day] += 1
        if day not in best or rev > best[day][0]:
            best[day] = (rev, name)
    all_days = [dt.date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1)]
    missing = [d for d in all_days if d not in best]
    multi = sorted(d.isoformat() for d, c in versions.items() if c > 1)
    return [(day, best[day][1]) for day in sorted(best)], missing, multi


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
        chosen, missing, multi = select_members(zf, ym)
        if len(missing) > 5:
            raise FormatError(f"{ym}: {len(missing)} trading days missing")
        n_values, out16_days, kinds, unrec = 0, [], collections.Counter(), collections.Counter()
        lo = hi = None
        for day, name in chosen:
            info = parse_member(zf.read(name), day, strict_contracts=False)
            v = info["values"]
            n_values += len(v)
            kinds.update(info["kinds"])
            unrec.update(info["unrecognised_contracts"])
            lo = min(v) if lo is None else min(lo, min(v))
            hi = max(v) if hi is None else max(hi, max(v))
            if min(v) < I16_MIN or max(v) > I16_MAX:
                out16_days.append(day.isoformat())
    return {"ym": ym, "sha256": digest, "days": len(chosen), "missing_days": [d.isoformat() for d in missing],
            "multi_version_days": multi, "trades": n_values, "min": lo, "max": hi,
            "contract_kinds": dict(kinds), "unrecognised_contracts": dict(unrec.most_common(5)),
            "days_outside_int16": out16_days}


def cmd_check_list(args):
    html = open(args.listing, encoding="utf-8", errors="replace").read()
    listed = {m.group(1): int(m.group(3)) for m in LISTING_ROW_RE.finditer(html)}
    if len(listed) < 50:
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
    excluded, missing_days, multi_version = [], [], []
    totals = collections.Counter()
    global_counts = collections.Counter()
    era_days_with_file = 0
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
            chosen, missing, multi = select_members(zf, src["year_month"])
            missing_days += [d.isoformat() for d in missing if ERA_START <= d <= ERA_END]
            multi_version += [d for d in multi if ERA_START.isoformat() <= d <= ERA_END.isoformat()]
            for day, name in chosen:
                if not ERA_START <= day <= ERA_END:
                    continue
                era_days_with_file += 1
                info = parse_member(zf.read(name), day, strict_contracts=True)
                if info["kinds"].get("hourly"):
                    raise SystemExit(f"FATAL: {day} holds {info['kinds']['hourly']} hourly contracts inside the QH era")
                values = info["values"]
                n = len(values)
                out16 = [v for v in values if v < I16_MIN or v > I16_MAX]
                if out16:
                    excluded.append({"trading_date": day.isoformat(), "source_member": name, "trades": n,
                                     "trades_outside_int16": len(out16), "min": min(values), "max": max(values)})
                    totals["excluded_trades"] += n
                    continue
                counts = collections.Counter(values)
                top_value, top_count = counts.most_common(1)[0]
                if n < 1000:
                    raise SystemExit(f"FATAL: {day} has only {n} trades")
                if len(counts) < 2:
                    raise SystemExit(f"FATAL: {day} sample is constant")
                payload = struct.pack(f"<{n}h", *values)
                h = hashlib.sha256(payload).hexdigest()
                if h in seen_hashes:
                    raise SystemExit(f"FATAL: {day} sample is byte-identical to {seen_hashes[h]}")
                seen_hashes[h] = day.isoformat()
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{day.strftime('%Y%m%d')}.bin"
                with open(os.path.join(root, rel), "wb") as fh:
                    fh.write(payload)
                rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "int",
                    "bit_width": 16,
                    "endianness": "little",
                    "element_size_bytes": 2,
                    "sample_size_bytes": 2 * n,
                    "value_count": n,
                    "trading_date": day.isoformat(),
                    "source_zip": src["file_name"],
                    "source_member": name,
                    "contracts": info["contracts"],
                    # index metadata only: share of adjacent rows whose Contrato differs (n-1 pairs)
                    "contract_switch_fraction": round(info["contract_switches"] / (n - 1), 6),
                    "trades_same_day_delivery": info["delivery"].get("same_day", 0),
                    "trades_next_day_delivery": info["delivery"].get("next_day", 0),
                    "min": min(values),
                    "max": max(values),
                    "distinct_values": len(counts),
                    "top_value": top_value,
                    "top_value_fraction": round(top_count / n, 6),
                    "negative_fraction": round(sum(c for v, c in counts.items() if v < 0) / n, 6),
                    "zero_fraction": round(counts.get(0, 0) / n, 6),
                    "sha256": h,
                })
                totals["values"] += n
                totals["bytes"] += 2 * n
                if top_count / n >= 0.8:
                    totals["days_top_value_ge_80pct"] += 1
                global_counts.update(counts)
        print(f"{src['year_month']}: cumulative samples={len(rows)} excluded={len(excluded)} values={totals['values']}", flush=True)
    era_days = (ERA_END - ERA_START).days + 1
    if era_days_with_file / era_days < MIN_COVERAGE:
        raise SystemExit(f"FATAL: only {era_days_with_file}/{era_days} era days have a source file")
    excl_frac = len(excluded) / era_days_with_file
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    values_sorted = sorted(r["value_count"] for r in rows)
    switch_sorted = sorted(r["contract_switch_fraction"] for r in rows)
    top_global = global_counts.most_common(1)[0]
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "era": [ERA_START.isoformat(), ERA_END.isoformat()],
        "era_calendar_days": era_days,
        "era_days_with_source_file": era_days_with_file,
        "era_days_missing_upstream": missing_days,
        "multi_version_days": multi_version,
        "sample_count": len(rows),
        "excluded_day_count": len(excluded),
        "excluded_day_fraction": round(excl_frac, 6),
        "excluded_trading_dates": [e["trading_date"] for e in excluded],
        "excluded_days": excluded,
        "excluded_trades": totals["excluded_trades"],
        "total_values": totals["values"],
        "total_size_bytes": totals["bytes"],
        "median_values": values_sorted[len(values_sorted) // 2],
        "min_values": values_sorted[0],
        "max_values": values_sorted[-1],
        "global_min": min(global_counts),
        "global_max": max(global_counts),
        "global_distinct_values": len(global_counts),
        "global_top_value": top_global[0],
        "global_top_value_fraction": round(top_global[1] / totals["values"], 6),
        "negative_fraction": round(sum(c for v, c in global_counts.items() if v < 0) / totals["values"], 6),
        "zero_fraction": round(global_counts.get(0, 0) / totals["values"], 6),
        "fraction_outside_int8": round(sum(c for v, c in global_counts.items() if v < -128 or v > 127) / totals["values"], 6),
        "days_top_value_ge_80pct": totals["days_top_value_ge_80pct"],
        "contract_switch_fraction_min_median_max": [switch_sorted[0], switch_sorted[len(switch_sorted) // 2],
                                                    switch_sorted[-1]],
        "contract_grouped_days": [r["trading_date"] for r in rows if r["contract_switch_fraction"] < 0.05],
        "top_values": global_counts.most_common(10),
    }
    with open(os.path.join(filtered_dir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "excluded_days"}, sort_keys=True))
    if excl_frac > MAX_EXCLUDED_FRACTION:
        raise SystemExit(f"FATAL: {len(excluded)}/{era_days_with_file} = {excl_frac:.2%} of era days exceed int16; "
                         f"above the {MAX_EXCLUDED_FRACTION:.0%} limit, the int16 framing would be selection-biased")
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
