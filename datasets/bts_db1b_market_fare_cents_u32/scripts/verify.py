#!/usr/bin/env python3
"""Independent verification of bts_db1b_market_fare_cents_u32.

usage: verify.py <data_root> <recipe_dir>

Re-derives every sample WITHOUT zipfile/csv: it reads the zip local header
itself, inflates the CSV member with a raw zlib.decompressobj(-15), checks the
CRC-32 and inflated size against the resources.tsv pins, splits lines on
bytes, takes Year/Quarter from the left (split) and MktFare from the right
(rsplit: the 7 trailing columns after MktFare are unquoted numerics), converts
MktFare to cents by digit concatenation, and compares the result byte for byte
with the stored sample. Same missing-value policy as build.py: every data row
is kept except negative -D.DD fares, which are dropped and must match the
index negative_fare_rows_dropped count (and stay <= 1e-4 of the file);
blank / malformed / >2-decimal / >= 2^32 values are fatal.

Also checks the index rows (fields, sizes, sha256, stored-dtype min/max and
stats), the exact sample file set, manifest sample_count / total_size_bytes,
and rejects degenerate samples (< 1,000 values, < 1,000 distinct values, one
value >= 50% of a sample, max <= 65535, zero fraction >= 25%).
"""
import array
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "bts_db1b_market_fare_cents_u32"
REGIME_SPLIT_YEAR = 2012
SERIES_EARLY = "mkt_fare_cents_2000_2011"
SERIES_LATE = "mkt_fare_cents_2012_2025"
# Regime guards on the fraction of itineraries whose market fares sum to whole dollars.
EARLY_ITIN_WHOLE_MAX = 0.5
LATE_ITIN_WHOLE_MIN = 0.95


def series_of(year):
    return SERIES_LATE if year >= REGIME_SPLIT_YEAR else SERIES_EARLY
HEADER_PREFIX = b'"ItinID","MktID","MktCoupons","Year","Quarter",'
HEADER_SUFFIX = b'"BulkFare","Passengers","MktFare","MktDistance","MktDistanceGroup","MktMilesFlown","NonStopMiles","ItinGeoType","MktGeoType",'
U32_LIMIT = 1 << 32
CHUNK = 1 << 22
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}

errors = []


def err(msg):
    errors.append(msg)
    print(f"verify: ERROR {msg}", flush=True)


def cents_of(field, year, lineno):
    if not field:
        raise ValueError(f"year {year} line {lineno}: blank MktFare")
    if b"." in field:
        ip, fp = field.split(b".", 1)
        if not (ip.isdigit() and fp.isdigit() and 1 <= len(fp) <= 2):
            raise ValueError(f"year {year} line {lineno}: bad MktFare {field!r}")
        c = int(ip + fp.ljust(2, b"0"))
    else:
        if not field.isdigit():
            raise ValueError(f"year {year} line {lineno}: bad MktFare {field!r}")
        c = int(field) * 100
    if c >= U32_LIMIT:
        raise ValueError(f"year {year} line {lineno}: MktFare {field!r} >= 2^32 cents")
    return c


def iter_member_lines(zpath, member, crc_pin, us_pin):
    with open(zpath, "rb") as fh:
        sig, _v, flag, meth, _t, _d, crc, cs, us, nl, el = struct.unpack("<IHHHHHIIIHH", fh.read(30))
        name = fh.read(nl).decode("ascii", "replace")
        fh.read(el)
        if sig != 0x04034B50 or name != member or meth != 8 or flag & 0x9:
            raise ValueError(f"{zpath}: unexpected local header ({sig:#x}, {name!r}, {meth}, {flag:#x})")
        if (crc, us) != (crc_pin, us_pin):
            raise ValueError(f"{zpath}: local header crc/size differ from pins")
        dec = zlib.decompressobj(-15)
        remaining = cs
        running_crc = 0
        produced = 0
        tail = b""
        while remaining:
            comp = fh.read(min(CHUNK, remaining))
            if not comp:
                raise ValueError(f"{zpath}: truncated member data")
            remaining -= len(comp)
            data = dec.decompress(comp)
            running_crc = zlib.crc32(data, running_crc)
            produced += len(data)
            buf = tail + data
            lines = buf.split(b"\n")
            tail = lines.pop()
            yield from lines
        data = dec.flush()
        running_crc = zlib.crc32(data, running_crc)
        produced += len(data)
        buf = tail + data
        lines = buf.split(b"\n")
        tail = lines.pop()
        yield from lines
        if tail:
            raise ValueError(f"{zpath}: member does not end with a newline")
        if not dec.eof:
            raise ValueError(f"{zpath}: deflate stream not terminated")
        if running_crc != crc_pin or produced != us_pin:
            raise ValueError(f"{zpath}: inflated crc {running_crc:08x}/{produced} != pins {crc_pin:08x}/{us_pin}")


def is_negative_fare(field):
    if not field.startswith(b"-"):
        return False
    ip, dot, fp = field[1:].partition(b".")
    return bool(dot) and ip.isdigit() and fp.isdigit() and len(fp) == 2


def rederive(zpath, member, year, crc_pin, us_pin):
    """Return (array('I'), negative_rows_dropped, itineraries, itineraries_with_whole_dollar_sum)."""
    negative = 0
    itins = 0
    itins_whole = 0
    cur_itin = None
    cur_sum = 0
    out = array.array("I")
    append = out.append
    ys = str(year).encode()
    first = True
    lineno = 0
    for line in iter_member_lines(zpath, member, crc_pin, us_pin):
        lineno += 1
        if first:
            if not (line.startswith(HEADER_PREFIX) and line.endswith(HEADER_SUFFIX) and line.count(b",") == 41):
                raise ValueError(f"{zpath}: unexpected header {line[:120]!r}")
            first = False
            continue
        left = line.split(b",", 5)
        if left[3] != ys or left[4] != b"1":
            raise ValueError(f"year {year} line {lineno}: Year/Quarter {left[3]!r}/{left[4]!r}")
        right = line.rsplit(b",", 8)
        if len(right) != 9 or right[8] != b"" or any(b'"' in f for f in right[2:8]):
            raise ValueError(f"year {year} line {lineno}: unexpected trailing columns {right[1:]!r}")
        if is_negative_fare(right[1]):
            negative += 1
            continue
        c = cents_of(right[1], year, lineno)
        append(c)
        if left[0] != cur_itin:
            if cur_itin is not None:
                itins += 1
                itins_whole += cur_sum % 100 == 0
            cur_itin = left[0]
            cur_sum = 0
        cur_sum += c
    if cur_itin is not None:
        itins += 1
        itins_whole += cur_sum % 100 == 0
    return out, negative, itins, itins_whole


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    mseries = {s["id"]: s for s in manifest["series"]}
    if sorted(mseries) != sorted([SERIES_EARLY, SERIES_LATE]):
        err(f"manifest series {sorted(mseries)} != the two regime series")
        return
    resources = []
    with open(os.path.join(recipe_dir, "resources.tsv"), encoding="ascii") as fh:
        next(fh)
        for line in fh:
            y, clen, crc, cs, us, _lm = line.rstrip("\n").split("\t")
            resources.append((int(y), int(clen), int(crc, 16), int(cs), int(us)))

    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="ascii") as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        err("duplicate sample_path rows in index")

    expected_paths = [f"samples/{DATASET_ID}/{series_of(y)}/{y}Q1.bin" for y, *_ in resources]
    sroot = os.path.join(data_root, "samples", DATASET_ID)
    on_disk = sorted(f"samples/{DATASET_ID}/{d}/{n}" for d in os.listdir(sroot)
                     for n in os.listdir(os.path.join(sroot, d)))
    if on_disk != sorted(expected_paths):
        err(f"sample file set mismatch: extra={sorted(set(on_disk) - set(expected_paths))} "
            f"missing={sorted(set(expected_paths) - set(on_disk))}")
    if sorted(by_path) != sorted(expected_paths):
        err("index sample_path set does not match the 26 expected samples")

    per_series = {SERIES_EARLY: [0, 0], SERIES_LATE: [0, 0]}  # [samples, bytes]
    total_bytes = 0
    total_values = 0
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    for (year, clen, crc, cs, us), rel in zip(resources, expected_paths):
        row = by_path.get(rel)
        if row is None:
            continue
        missing = INDEX_KEYS - set(row)
        if missing:
            err(f"{rel}: index row missing {sorted(missing)}")
        sid = series_of(year)
        fixed = {"dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "uint",
                 "bit_width": 32, "endianness": "little", "element_size_bytes": 4}
        for k, v in fixed.items():
            if row.get(k) != v:
                err(f"{rel}: index {k}={row.get(k)!r} != {v!r}")
        zpath = os.path.join(dl, f"Origin_and_Destination_Survey_DB1BMarket_{year}_1.zip")
        if os.path.getsize(zpath) != clen:
            err(f"{zpath}: size differs from pin")
            continue
        member = f"Origin_and_Destination_Survey_DB1BMarket_{year}_1.csv"
        try:
            derived, negative, itins, itins_whole = rederive(zpath, member, year, crc, us)
        except ValueError as exc:
            err(str(exc))
            continue
        if row.get("negative_fare_rows_dropped") != negative:
            err(f"{rel}: index negative_fare_rows_dropped {row.get('negative_fare_rows_dropped')} != re-derived {negative}")
        itin_frac = itins_whole / max(1, itins)
        if row.get("itinerary_count") != itins or abs(
                row.get("itinerary_sum_whole_dollar_fraction", -1) - round(itin_frac, 6)) > 1e-9:
            err(f"{rel}: index itinerary_count / itinerary_sum_whole_dollar_fraction mismatch")
        if sid == SERIES_EARLY and itin_frac >= EARLY_ITIN_WHOLE_MAX:
            err(f"{rel}: itinerary whole-dollar-sum fraction {itin_frac:.4f} does not match the 2000-2011 regime")
        if sid == SERIES_LATE and itin_frac <= LATE_ITIN_WHOLE_MIN:
            err(f"{rel}: itinerary whole-dollar-sum fraction {itin_frac:.4f} does not match the 2012-2025 regime")
        if negative > 1e-4 * (len(derived) + negative):
            err(f"{rel}: {negative} negative MktFare rows exceed 1e-4 of the file")
        if sys.byteorder != "little":
            derived.byteswap()
        with open(os.path.join(data_root, rel), "rb") as fh:
            stored_bytes = fh.read()
        if stored_bytes != derived.tobytes():
            err(f"{rel}: stored bytes differ from independent re-derivation")
            continue
        stored = array.array("I")
        stored.frombytes(stored_bytes)
        if sys.byteorder != "little":
            stored.byteswap()
        n = len(stored)
        if row.get("value_count") != n or row.get("sample_size_bytes") != len(stored_bytes):
            err(f"{rel}: index value_count/sample_size_bytes mismatch")
        if row.get("sha256") != hashlib.sha256(stored_bytes).hexdigest():
            err(f"{rel}: index sha256 mismatch")
        if row.get("min") != min(stored) or row.get("max") != max(stored):
            err(f"{rel}: index min/max differ from stored uint32 values")
        counts = collections.Counter(stored)
        zero = counts.get(0, 0)
        if row.get("zero_count") != zero:
            err(f"{rel}: index zero_count mismatch")
        top_value, top_count = counts.most_common(1)[0]
        lag_eq = sum(1 for a, b in zip(stored, stored[1:]) if a == b) / max(1, n - 1)
        if abs(row.get("lag1_equal_fraction", -1) - round(lag_eq, 6)) > 1e-9:
            err(f"{rel}: index lag1_equal_fraction mismatch")
        if n < 1000:
            err(f"{rel}: only {n} values")
        if len(counts) < 1000:
            err(f"{rel}: only {len(counts)} distinct values")
        if top_count / n >= 0.5:
            err(f"{rel}: value {top_value} is {top_count / n:.1%} of the sample")
        if max(stored) <= 65535:
            err(f"{rel}: max {max(stored)} does not use the upper uint32 bytes")
        if zero / n >= 0.25:
            err(f"{rel}: zero fraction {zero / n:.2%} >= 25%")
        per_series[sid][0] += 1
        per_series[sid][1] += len(stored_bytes)
        total_bytes += len(stored_bytes)
        total_values += n
        print(f"ok year={year} values={n} distinct={len(counts)} zeros={zero} top={top_value}:{top_count / n:.4f} "
              f"lag1eq={lag_eq:.4f} min={min(stored)} max={max(stored)} neg_dropped={negative} "
              f"itin_sum_whole$={itin_frac:.4f} series={sid}", flush=True)

    for sid, (cnt, nbytes) in per_series.items():
        s = mseries[sid]
        if s.get("sample_count") != cnt:
            err(f"manifest {sid} sample_count {s.get('sample_count')} != realized {cnt}")
        if s.get("total_size_bytes") != nbytes:
            err(f"manifest {sid} total_size_bytes {s.get('total_size_bytes')} != realized {nbytes}")
        print(f"series={sid} samples={cnt} bytes={nbytes}")
    if total_bytes > 1_000_000_000:
        err(f"primary output {total_bytes} exceeds 1,000,000,000 bytes")
    print(f"samples={len(expected_paths)} total_values={total_values} total_size_bytes={total_bytes}")


if __name__ == "__main__":
    main()
    if errors:
        print(f"verify: FAILED with {len(errors)} error(s)", file=sys.stderr)
        sys.exit(1)
    print("verify: OK")
