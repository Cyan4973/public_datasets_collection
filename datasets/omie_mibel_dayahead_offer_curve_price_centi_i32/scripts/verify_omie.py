#!/usr/bin/env python3
"""Independent verifier for omie_mibel_dayahead_offer_curve_price_centi_i32.

Does not import scripts/omie.py. Re-reads every pinned monthly zip, re-selects
the highest-revision member per auction day, re-parses rows with csv.reader,
re-converts prices with its own digit arithmetic, derives the expected hourly
period count from the Europe/Madrid time zone (zoneinfo), and byte-compares
every sample. Also re-checks the index fields, manifest totals and
degeneracy rules (constant, >= 80 % single-value fill, duplicates, width).

usage: verify_omie.py REPO_ROOT DATA_ROOT RECIPE_DIR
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
from zoneinfo import ZoneInfo

DATASET_ID = "omie_mibel_dayahead_offer_curve_price_centi_i32"
SERIES_ID = "offer_price_centi_i32"
MADRID = ZoneInfo("Europe/Madrid")
LO, HI = -50000, 400000   # SDAC harmonised min/max clearing price, EUR-cents/MWh


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def hours_in_day(day):
    start = dt.datetime(day.year, day.month, day.day, tzinfo=MADRID)
    nxt = day + dt.timedelta(days=1)
    end = dt.datetime(nxt.year, nxt.month, nxt.day, tzinfo=MADRID)
    return int((end.astimezone(dt.timezone.utc) - start.astimezone(dt.timezone.utc)).total_seconds() // 3600)


def cents(text):
    """'-1.999,99' -> -199999 ; '0' -> 0. Strict: two decimals or bare zero."""
    neg = text.startswith("-")
    body = text[1:] if neg else text
    if body == "0":
        return 0
    if "," not in body:
        fail(f"price without decimal comma: {text!r}")
    whole, frac = body.split(",", 1)
    if len(frac) != 2 or not frac.isdigit():
        fail(f"price without exactly two decimals: {text!r}")
    groups = whole.split(".")
    if len(groups) > 1 and (not 1 <= len(groups[0]) <= 3 or any(len(g) != 3 for g in groups[1:])):
        fail(f"bad thousands grouping: {text!r}")
    digits = "".join(groups)
    if not digits.isdigit():
        fail(f"non-digit price: {text!r}")
    value = 0
    for ch in digits + frac:
        value = value * 10 + (ord(ch) - 48)
    return -value if neg else value


def member_rows(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    reader = csv.reader(io.StringIO(text), delimiter=";")
    started = False
    ncol = None
    for rec in reader:
        rec = [c.strip() for c in rec]
        while rec and rec[-1] == "":
            rec.pop()
        if not started:
            if rec and rec[0] in ("Hora", "Periodo"):
                started = True
                ncol = len(rec)
                if ncol not in (8, 9) or rec[6] != "Precio Compra/Venta" or rec[4] != "Tipo Oferta":
                    fail(f"unexpected header {rec}")
            continue
        if not rec:
            continue
        if len(rec) != ncol:
            fail(f"row width {len(rec)} != {ncol}: {rec}")
        yield rec
    if not started:
        fail("no header row")


def expected_sample(raw, day):
    want_date = day.strftime("%d/%m/%Y")
    out = array.array("i")
    periods = set()
    sides = collections.Counter()
    for rec in member_rows(raw):
        if rec[1] != want_date:
            fail(f"{day}: row date {rec[1]}")
        if rec[4] not in ("C", "V") or rec[7] not in ("O", "C"):
            fail(f"{day}: side/status {rec[4]}/{rec[7]}")
        if rec[7] != "O":
            continue
        v = cents(rec[6])
        if not LO <= v <= HI:
            fail(f"{day}: price {v} outside limits")
        out.append(v)
        periods.add(int(rec[0]))
        sides[rec[4]] += 1
    n = hours_in_day(day)
    if periods != set(range(1, n + 1)):
        fail(f"{day}: periods {min(periods)}..{max(periods)} count {len(periods)}, Madrid day has {n} hours")
    if sys.byteorder != "little":
        out.byteswap()
    return out, n, sides


def main():
    repo_root, data_root, recipe_dir = sys.argv[1:4]
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest must declare exactly one primary series offer_price_centi_i32")
    series = series[0]
    sources = []
    with open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                sources.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    if [s["year_month"] for s in sources] != [f"{y}{m:02d}" for y in (2024, 2025) for m in range(1, 13) if (y, m) <= (2025, 9)]:
        fail("sources.tsv must list exactly 202401..202509")
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    recorded = {}
    sums_path = os.path.join(dl, "SHA256SUMS")
    if os.path.isfile(sums_path):
        for line in open(sums_path, encoding="utf-8"):
            p = line.split()
            if len(p) == 2:
                recorded[p[1].lstrip("*")] = p[0]
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(index_path, encoding="utf-8") if l.strip()]
    by_date = {r["auction_date"]: r for r in rows}
    if len(by_date) != len(rows):
        fail("duplicate auction_date rows in index")
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    if len(on_disk) != len(rows):
        fail(f"{len(on_disk)} files on disk vs {len(rows)} index rows")
    checked = 0
    total_values = total_bytes = outside16 = 0
    hashes = set()
    expected_dates = []
    for src in sources:
        path = os.path.join(dl, "monthly", src["file_name"])
        h = hashlib.sha256(open(path, "rb").read()).hexdigest()
        if os.path.getsize(path) != int(src["bytes"]):
            fail(f"{path}: size mismatch")
        want = (src["sha256"] if src["sha256"] != "-" else "") or recorded.get(src["file_name"])
        if h != want:
            fail(f"{path}: sha256 {h} != {want}")
        y, m = int(src["year_month"][:4]), int(src["year_month"][4:])
        with zipfile.ZipFile(path) as zf:
            best = {}
            for name in zf.namelist():
                stem, _, rev = name.rpartition(".")
                if not stem.startswith("curva_pbc_uof_") or not rev.isdigit():
                    fail(f"unexpected member {name}")
                day = dt.date(int(stem[14:18]), int(stem[18:20]), int(stem[20:22]))
                if best.get(day, (-1,))[0] < int(rev):
                    best[day] = (int(rev), name)
            days = [dt.date(y, m, d) for d in range(1, calendar.monthrange(y, m)[1] + 1)]
            if sorted(best) != days:
                fail(f"{src['year_month']}: auction days do not cover the month")
            for day in days:
                expected_dates.append(day.isoformat())
                name = best[day][1]
                payload, n_hours, sides = expected_sample(zf.read(name), day)
                blob = payload.tobytes()
                row = by_date.get(day.isoformat())
                if row is None:
                    fail(f"{day}: missing from index")
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{day.strftime('%Y%m%d')}.bin"
                if row["sample_path"] != rel or row["source_member"] != name:
                    fail(f"{day}: sample_path/source_member mismatch")
                got = open(os.path.join(data_root, rel), "rb").read()
                if got != blob:
                    fail(f"{day}: sample bytes differ from independent re-derivation")
                n = len(payload)
                vals = payload.tolist()
                cnt = collections.Counter(vals)
                top = cnt.most_common(1)[0][1]
                checks = {
                    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                    "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                    "sample_size_bytes": 4 * n, "value_count": n, "periods": n_hours,
                    "buy_offer_rows": sides["C"], "sell_offer_rows": sides["V"],
                    "min": min(vals), "max": max(vals), "distinct_values": len(cnt),
                    "sha256": hashlib.sha256(blob).hexdigest(),
                }
                for k, v in checks.items():
                    if row.get(k) != v:
                        fail(f"{day}: index {k}={row.get(k)!r}, expected {v!r}")
                if n < 1000 or len(cnt) < 2:
                    fail(f"{day}: degenerate sample ({n} values, {len(cnt)} distinct)")
                if top / n >= 0.8:
                    fail(f"{day}: single value fills {top / n:.1%}")
                if checks["sha256"] in hashes:
                    fail(f"{day}: duplicate sample bytes")
                hashes.add(checks["sha256"])
                total_values += n
                total_bytes += 4 * n
                outside16 += sum(c for v, c in cnt.items() if v < -32768 or v > 32767)
                checked += 1
        print(f"{src['year_month']}: verified cumulative {checked} samples", flush=True)
    if [r["auction_date"] for r in rows] != expected_dates:
        fail("index order is not auction-date order or has extra rows")
    if series["sample_count"] != checked or series["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {checked}/{total_bytes}")
    share16 = outside16 / total_values
    if share16 < 0.01:
        fail(f"only {share16:.4%} of values need more than 16 bits; int32 would be hollow")
    print(json.dumps({"verified_samples": checked, "total_values": total_values,
                      "total_size_bytes": total_bytes, "fraction_outside_int16": round(share16, 6)}))
    print("VERIFY OK")


if __name__ == "__main__":
    main()
