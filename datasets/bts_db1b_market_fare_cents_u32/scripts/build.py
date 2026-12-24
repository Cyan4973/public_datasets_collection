#!/usr/bin/env python3
"""Build bts_db1b_market_fare_cents_u32 from the local PREZIP zips.

usage: build.py <data_root> <recipe_dir>

For each year in resources.tsv, stream-inflate the CSV member of
downloads/<id>/Origin_and_Destination_Survey_DB1BMarket_<YYYY>_1.zip with
zipfile (no extraction to disk; CRC-32 checked by zipfile at EOF), parse it
with csv.reader, look up MktFare / Year / Quarter by header name, convert every
MktFare decimal string exactly (integer arithmetic, never float) to integer
cents and write one little-endian uint32 sample per file in published row
order:
  samples/<id>/mkt_fare_cents_2000_2011/<YYYY>Q1.bin   (years 2000-2011)
  samples/<id>/mkt_fare_cents_2012_2025/<YYYY>Q1.bin   (years 2012-2025)
plus index/<id>/samples.jsonl and filtered/<id>/ingest_stats.json.

Policy: every data row is kept except rows whose MktFare is a negative
decimal (-D.DD, 12 rows in all 26 files: 2003: 9, 2004: 2, 2009: 1), which
cannot be represented in uint32; they are dropped and counted per sample
(negative_fare_rows_dropped). More than NEG_MAX_FRACTION of a file being
negative is fatal. Blank, non-numeric, >2-decimal or >= 2^32-cent MktFare
values are fatal, as are rows with a field count other than 42 or Year/Quarter
other than <YYYY>/1. Zero fares are real source values (award / zero-fare
tickets) and are kept.
"""
import array
import csv
import hashlib
import io
import json
import os
import re
import shutil
import sys
import zipfile

DATASET_ID = "bts_db1b_market_fare_cents_u32"
# Two proration regimes of the same published field (see README "Regimes"):
# 2000-2011 per-market fares do not add up to whole-dollar itinerary totals
# (rounded-yield arithmetic, rows ordered by fare within a route); from 2012 on
# they add up to whole dollars for ~99.8% of itineraries (exact split).
REGIME_SPLIT_YEAR = 2012
SERIES_EARLY = "mkt_fare_cents_2000_2011"
SERIES_LATE = "mkt_fare_cents_2012_2025"


def series_of(year):
    return SERIES_LATE if year >= REGIME_SPLIT_YEAR else SERIES_EARLY
EXPECTED_COLUMNS = [
    "ItinID", "MktID", "MktCoupons", "Year", "Quarter", "OriginAirportID", "OriginAirportSeqID",
    "OriginCityMarketID", "Origin", "OriginCountry", "OriginStateFips", "OriginState",
    "OriginStateName", "OriginWac", "DestAirportID", "DestAirportSeqID", "DestCityMarketID",
    "Dest", "DestCountry", "DestStateFips", "DestState", "DestStateName", "DestWac",
    "AirportGroup", "WacGroup", "TkCarrierChange", "TkCarrierGroup", "OpCarrierChange",
    "OpCarrierGroup", "RPCarrier", "TkCarrier", "OpCarrier", "BulkFare", "Passengers",
    "MktFare", "MktDistance", "MktDistanceGroup", "MktMilesFlown", "NonStopMiles",
    "ItinGeoType", "MktGeoType", "",
]
FARE_RE = re.compile(r"(\d+)(?:\.(\d{1,2}))?")
NEG_RE = re.compile(r"-\d+\.\d\d")
NEG_MAX_FRACTION = 1e-4
U32_LIMIT = 1 << 32


class BuildError(Exception):
    pass


def parse_cents(text):
    """Exact decimal-string -> integer cents. Returns (cents, canonical_two_decimals)."""
    m = FARE_RE.fullmatch(text)
    if m is None:
        raise BuildError(f"MktFare {text!r} is not a non-negative decimal with <= 2 fraction digits")
    ip, fp = m.groups()
    if fp is None:
        cents = int(ip) * 100
    elif len(fp) == 1:
        cents = int(ip) * 100 + int(fp) * 10
    else:
        cents = int(ip) * 100 + int(fp)
    if cents >= U32_LIMIT:
        raise BuildError(f"MktFare {text!r} -> {cents} cents does not fit uint32")
    return cents, fp is not None and len(fp) == 2


def convert_csv_stream(text_stream, year):
    """Parse one DB1B Market CSV text stream; return (array('I'), stats)."""
    reader = csv.reader(text_stream)
    header = next(reader)
    if header != EXPECTED_COLUMNS:
        raise BuildError(f"year {year}: unexpected header {header}")
    fi = header.index("MktFare")
    ii = header.index("ItinID")
    yi = header.index("Year")
    qi = header.index("Quarter")
    ncol = len(header)
    ys = str(year)
    out = array.array("I")
    append = out.append
    noncanonical = 0
    negative = 0
    itins = 0
    itins_whole = 0
    cur_itin = None
    cur_sum = 0
    for lineno, row in enumerate(reader, start=2):
        if len(row) != ncol:
            raise BuildError(f"year {year} line {lineno}: {len(row)} fields")
        if row[yi] != ys or row[qi] != "1":
            raise BuildError(f"year {year} line {lineno}: Year/Quarter {row[yi]}/{row[qi]}")
        if NEG_RE.fullmatch(row[fi]):
            negative += 1
            continue
        try:
            cents, canonical = parse_cents(row[fi])
        except BuildError as exc:
            raise BuildError(f"year {year} line {lineno}: {exc}") from None
        if not canonical:
            noncanonical += 1
        append(cents)
        if row[ii] != cur_itin:
            if cur_itin is not None:
                itins += 1
                itins_whole += cur_sum % 100 == 0
            cur_itin = row[ii]
            cur_sum = 0
        cur_sum += cents
    if negative > NEG_MAX_FRACTION * (len(out) + negative):
        raise BuildError(f"year {year}: {negative} negative MktFare rows exceed {NEG_MAX_FRACTION:.0e} of the file")
    if cur_itin is not None:
        itins += 1
        itins_whole += cur_sum % 100 == 0
    return out, {"noncanonical_fare_strings": noncanonical, "negative_fare_rows_dropped": negative,
                 "itinerary_count": itins,
                 "itinerary_sum_whole_dollar_fraction": round(itins_whole / max(1, itins), 6)}


def sample_stats(values):
    n = len(values)
    if n == 0:
        raise BuildError("empty sample")
    # min/max computed from the stored uint32 values
    zeros = 0
    whole = 0
    half = 0
    lag_eq = 0
    prev = None
    for v in values:
        if v == 0:
            zeros += 1
        r = v % 100
        if r == 0:
            whole += 1
            half += 1
        elif r == 50:
            half += 1
        if v == prev:
            lag_eq += 1
        prev = v
    return {
        "min": min(values),
        "max": max(values),
        "zero_count": zeros,
        "whole_dollar_fraction": round(whole / n, 6),
        "half_dollar_lattice_fraction": round(half / n, 6),
        "lag1_equal_fraction": round(lag_eq / max(1, n - 1), 6),
    }


def read_resources(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "resources.tsv"), encoding="ascii") as fh:
        next(fh)
        for line in fh:
            year, clen, crc, cs, us, _lm = line.rstrip("\n").split("\t")
            rows.append((int(year), int(clen), int(crc, 16), int(cs), int(us)))
    return rows


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    if sys.byteorder != "little":
        raise SystemExit("build.py assumes a little-endian host (array('I') written natively)")
    if array.array("I").itemsize != 4:
        raise SystemExit("array('I') is not 4 bytes on this platform")
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    sroot = os.path.join(data_root, "samples", DATASET_ID)
    if os.path.isdir(sroot):
        shutil.rmtree(sroot)  # generated output only: drop stale series directories
    for sid in (SERIES_EARLY, SERIES_LATE):
        os.makedirs(os.path.join(sroot, sid), exist_ok=True)
    idir = os.path.join(data_root, "index", DATASET_ID)
    fdir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (idir, fdir):
        os.makedirs(d, exist_ok=True)

    index_rows = []
    per_year = []
    for year, clen, crc, cs, us in read_resources(recipe_dir):
        zpath = os.path.join(dl, f"Origin_and_Destination_Survey_DB1BMarket_{year}_1.zip")
        if not os.path.isfile(zpath) or os.path.getsize(zpath) != clen:
            raise BuildError(f"missing or wrong-size download {zpath}; run download.sh")
        member = f"Origin_and_Destination_Survey_DB1BMarket_{year}_1.csv"
        with zipfile.ZipFile(zpath) as zf:
            info = zf.getinfo(member)
            if (info.CRC, info.compress_size, info.file_size) != (crc, cs, us):
                raise BuildError(f"{zpath}: member crc/sizes differ from resources.tsv pins")
            with zf.open(member) as raw:
                text = io.TextIOWrapper(raw, encoding="latin-1", newline="")
                values, extra = convert_csv_stream(text, year)
        stats = sample_stats(values)
        sid = series_of(year)
        rel = f"samples/{DATASET_ID}/{sid}/{year}Q1.bin"
        dst = os.path.join(data_root, rel)
        payload = values.tobytes()
        with open(dst + ".tmp", "wb") as fh:
            fh.write(payload)
        os.replace(dst + ".tmp", dst)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": sid,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "year": year,
            "quarter": 1,
            "source_file": os.path.basename(zpath),
            "source_member": member,
            "sha256": hashlib.sha256(payload).hexdigest(),
            **stats,
            **extra,
        }
        index_rows.append(row)
        per_year.append({k: row[k] for k in ("year", "series_id", "itinerary_sum_whole_dollar_fraction", "value_count", "zero_count", "min", "max",
                                             "whole_dollar_fraction", "half_dollar_lattice_fraction",
                                             "lag1_equal_fraction", "noncanonical_fare_strings",
                                             "negative_fare_rows_dropped")})
        print(f"built year={year} values={len(values)} bytes={len(payload)} zeros={stats['zero_count']} "
              f"min={stats['min']} max={stats['max']} whole$={stats['whole_dollar_fraction']} "
              f"half$={stats['half_dollar_lattice_fraction']} lag1eq={stats['lag1_equal_fraction']} "
              f"noncanonical={extra['noncanonical_fare_strings']} "
              f"neg_dropped={extra['negative_fare_rows_dropped']} "
              f"itin_sum_whole$={extra['itinerary_sum_whole_dollar_fraction']}", flush=True)

    tmp = os.path.join(idir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idir, "samples.jsonl"))
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    total_values = sum(r["value_count"] for r in index_rows)
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="ascii") as fh:
        json.dump({"samples": len(index_rows), "total_values": total_values,
                   "total_size_bytes": total_bytes, "per_year": per_year}, fh, indent=1)
    print(f"samples={len(index_rows)} total_values={total_values} total_size_bytes={total_bytes}")


if __name__ == "__main__":
    try:
        main()
    except BuildError as exc:
        print(f"build: FATAL {exc}", file=sys.stderr)
        sys.exit(1)
