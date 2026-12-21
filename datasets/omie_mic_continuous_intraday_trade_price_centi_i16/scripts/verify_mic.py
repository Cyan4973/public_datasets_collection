#!/usr/bin/env python3
"""Independent verifier for omie_mic_continuous_intraday_trade_price_centi_i16.

Does not import scripts/omie_mic.py. Re-reads every pinned monthly zip,
re-selects the highest-version member per trading day, re-parses the rows
with csv.reader, re-converts Precio with its own digit arithmetic, re-applies
the era window and the whole-day int16 exclusion rule, and byte-compares every
sample. Also checks the index fields, the manifest totals and excluded-day
list, the excluded-day ceiling (5 %), and degeneracy rules.

usage: verify_mic.py REPO_ROOT DATA_ROOT RECIPE_DIR
"""
import array
import calendar
import collections
import csv
import datetime as dt
import hashlib
import io
import json
import os
import sys
import tomllib
import zipfile

DATASET_ID = "omie_mic_continuous_intraday_trade_price_centi_i16"
SERIES_ID = "trade_price_centi_i16"
FIRST, LAST = dt.date(2025, 3, 19), dt.date(2026, 8, 31)


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def cents(text):
    """'-1.975,21' -> -197521 ; '0' -> 0. Strict: two decimals or bare zero."""
    neg = text.startswith("-")
    body = text[1:] if neg else text
    if body == "0":
        return 0
    if body.count(",") != 1:
        fail(f"price without a single decimal comma: {text!r}")
    whole, frac = body.split(",")
    if len(frac) != 2 or not frac.isdigit():
        fail(f"price without exactly two decimals: {text!r}")
    groups = whole.split(".")
    if len(groups) > 1 and (not 1 <= len(groups[0]) <= 3 or any(len(g) != 3 for g in groups[1:])):
        fail(f"bad thousands grouping: {text!r}")
    digits = "".join(groups)
    if not digits or not digits.isdigit():
        fail(f"non-digit price: {text!r}")
    value = 0
    for ch in digits + frac:
        value = value * 10 + (ord(ch) - 48)
    return -value if neg else value


def is_quarter_hour(contract, day):
    # 'YYYYMMDD HH:MM-YYYYMMDD HH:MM'; on the DST fall-back day either time may
    # carry an 'A'/'B' suffix naming the first/second pass of the repeated hour.
    ends = contract.split("-")
    if len(ends) != 2:
        return False
    parsed = []
    for end in ends:
        if end[-1:] in ("A", "B"):
            end = end[:-1]
        if len(end) != 14 or end[8] != " " or end[11] != ":" or not (end[:8] + end[9:11] + end[12:]).isdigit():
            return False
        parsed.append((dt.date(int(end[0:4]), int(end[4:6]), int(end[6:8])), int(end[12:14])))
    (start_day, m0), (_, m1) = parsed
    if start_day not in (day, day + dt.timedelta(days=1)):
        return False
    return m0 % 15 == 0 and m1 == (m0 + 15) % 60


def member_prices(raw, day):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    want = day.strftime("%d/%m/%Y")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    if "XBID" not in rows[0][4] or rows[0][3] != want:
        fail(f"{day}: title row {rows[0][:5]}")
    hdr = rows[2]
    if hdr[0] != "Fecha" or hdr[1] != "Contrato" or hdr[8] != "Precio" or hdr[9] != "Cantidad":
        fail(f"{day}: header {hdr}")
    wide = []
    contracts = []
    for rec in rows[3:]:
        if not any(c.strip() for c in rec):
            continue
        if len(rec) != 12 or rec[11] != "":
            fail(f"{day}: row shape {rec}")
        if rec[0] != want:
            fail(f"{day}: Fecha {rec[0]}")
        if not is_quarter_hour(rec[1], day):
            fail(f"{day}: non-quarter-hour contract {rec[1]!r} in the QH era")
        v = cents(rec[8].strip())
        wide.append(v)
        contracts.append(rec[1])
    switches = sum(1 for a, b in zip(contracts, contracts[1:]) if a != b)
    return wide, switches


def main():
    repo_root, data_root, recipe_dir = sys.argv[1:4]
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary" or len(manifest["series"]) != 1:
        fail("manifest must declare exactly one series, primary trade_price_centi_i16")
    series = series[0]
    sources = []
    with open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                sources.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    want_months = [f"{y}{m:02d}" for y in (2025, 2026) for m in range(1, 13) if (2025, 3) <= (y, m) <= (2026, 8)]
    if [s["year_month"] for s in sources] != want_months:
        fail("sources.tsv must list exactly 202503..202608")
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    recorded = {}
    sums_path = os.path.join(dl, "SHA256SUMS")
    if os.path.isfile(sums_path):
        for line in open(sums_path, encoding="utf-8"):
            p = line.split()
            if len(p) == 2:
                recorded[p[1].lstrip("*")] = p[0]
    rows = [json.loads(l) for l in open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8") if l.strip()]
    by_date = {r["trading_date"]: r for r in rows}
    if len(by_date) != len(rows):
        fail("duplicate trading_date rows in index")
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    if len(os.listdir(sample_dir)) != len(rows):
        fail("sample file count != index row count")
    kept_dates, excluded_dates = [], []
    total_values = total_bytes = 0
    hashes = set()
    global_counts = collections.Counter()
    days_with_file = 0
    switch_fracs = []
    for src in sources:
        path = os.path.join(dl, "monthly", src["file_name"])
        blob = open(path, "rb").read()
        if len(blob) != int(src["bytes"]):
            fail(f"{path}: size mismatch")
        want = (src["sha256"] if src["sha256"] != "-" else "") or recorded.get(src["file_name"])
        if hashlib.sha256(blob).hexdigest() != want:
            fail(f"{path}: sha256 mismatch")
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            best = {}
            for name in zf.namelist():
                stem, _, ver = name.rpartition(".")
                if not stem.startswith("trades_") or len(stem) != 15 or not ver.isdigit():
                    fail(f"unexpected member {name}")
                day = dt.date(int(stem[7:11]), int(stem[11:13]), int(stem[13:15]))
                if best.get(day, (-1,))[0] < int(ver):
                    best[day] = (int(ver), name)
            for day in sorted(best):
                if not FIRST <= day <= LAST:
                    continue
                days_with_file += 1
                name = best[day][1]
                wide, switches = member_prices(zf.read(name), day)
                if min(wide) < -32768 or max(wide) > 32767:
                    excluded_dates.append(day.isoformat())
                    if day.isoformat() in by_date:
                        fail(f"{day}: has values outside int16 but is in the index")
                    continue
                payload = array.array("h", wide)
                if sys.byteorder != "little":
                    payload.byteswap()
                data = payload.tobytes()
                row = by_date.get(day.isoformat())
                if row is None:
                    fail(f"{day}: missing from index")
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{day.strftime('%Y%m%d')}.bin"
                if row["sample_path"] != rel or row["source_member"] != name:
                    fail(f"{day}: sample_path/source_member mismatch")
                if open(os.path.join(data_root, rel), "rb").read() != data:
                    fail(f"{day}: sample bytes differ from independent re-derivation")
                n = len(wide)
                cnt = collections.Counter(wide)
                checks = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                          "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                          "sample_size_bytes": 2 * n, "value_count": n, "min": min(wide), "max": max(wide),
                          "distinct_values": len(cnt), "sha256": hashlib.sha256(data).hexdigest(),
                          "contract_switch_fraction": round(switches / (n - 1), 6)}
                for k, v in checks.items():
                    if row.get(k) != v:
                        fail(f"{day}: index {k}={row.get(k)!r}, expected {v!r}")
                if n < 1000 or len(cnt) < 2:
                    fail(f"{day}: degenerate sample ({n} values, {len(cnt)} distinct)")
                if checks["sha256"] in hashes:
                    fail(f"{day}: duplicate sample bytes")
                hashes.add(checks["sha256"])
                kept_dates.append(day.isoformat())
                switch_fracs.append(switches / (n - 1))
                total_values += n
                total_bytes += 2 * n
                global_counts.update(cnt)
        print(f"{src['year_month']}: kept {len(kept_dates)} excluded {len(excluded_dates)}", flush=True)
    era_days = (LAST - FIRST).days + 1
    if days_with_file < 0.95 * era_days:
        fail(f"only {days_with_file}/{era_days} era days have a source file")
    if [r["trading_date"] for r in rows] != kept_dates:
        fail("index order is not trading-date order or has extra rows")
    if series["sample_count"] != len(kept_dates) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(kept_dates)}/{total_bytes}")
    if sorted(series.get("int16_excluded_trading_days", [])) != excluded_dates:
        fail(f"manifest int16_excluded_trading_days != realized {excluded_dates}")
    frac = len(excluded_dates) / days_with_file
    if frac > 0.05:
        fail(f"{frac:.2%} of era days excluded for int16 overflow (> 5 %)")
    top = global_counts.most_common(1)[0][1] / total_values
    if top >= 0.5:
        fail(f"one value fills {top:.1%} of the series")
    wide8 = sum(c for v, c in global_counts.items() if v < -128 or v > 127) / total_values
    if wide8 < 0.10:
        fail(f"only {wide8:.1%} of values need more than 8 bits; int16 would be hollow")
    # Documented structure: file order is an execution-time tape interleaving contracts on almost
    # every day; only a handful of days may come contract-grouped upstream.
    switch_fracs.sort()
    median_switch = switch_fracs[len(switch_fracs) // 2]
    grouped = sum(1 for f in switch_fracs if f < 0.05)
    if not 0.4 <= median_switch <= 0.8 or grouped > 5:
        fail(f"file-order structure changed: median contract switch {median_switch:.3f}, {grouped} grouped days")
    print(json.dumps({"verified_samples": len(kept_dates),
                      "contract_switch_fraction_median": round(median_switch, 6), "contract_grouped_days": grouped, "excluded_days": len(excluded_dates),
                      "excluded_fraction": round(frac, 6), "era_days_with_file": days_with_file,
                      "total_values": total_values, "total_size_bytes": total_bytes,
                      "top_value_fraction": round(top, 6), "fraction_outside_int8": round(wide8, 6)}))
    print("VERIFY OK")


if __name__ == "__main__":
    main()
