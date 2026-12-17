#!/usr/bin/env python3
"""Independently re-derive and check the time_firstbyte uint32 samples.

Usage: verify_samples.py <DATA_ROOT> <manifest.toml>

The microsecond conversion here does not use decimal: each token is split
into sign, integer digits, fraction digits and exponent and scaled with
exact integer arithmetic. The missing-value policy is the same as in
build_samples.py: every row must convert; missing tokens ('' '-' NaN nan null
NULL \\N), non-finite or unparseable tokens, non-integral microseconds,
negatives and values >= 2**32 are all fatal.
"""

import array
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tomllib
import multiprocessing

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from days import (  # noqa: E402
    DATASET_ID, DAYS, HEADER, SERIES_ID, file_name,
)

MISSING = {b"", b"-", b"NaN", b"nan", b"null", b"NULL", b"\\N"}
NONFINITE = re.compile(rb"^[+-]?(inf|infinity|s?nan)$", re.IGNORECASE)
NUMBER = re.compile(rb"^([+-]?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$")


class Fatal(Exception):
    pass


def micros(tok: bytes):
    """Exact integer microseconds of a decimal token; Fatal otherwise."""
    if tok in MISSING:
        raise Fatal(f"missing time_firstbyte {tok!r}")
    if NONFINITE.match(tok):
        raise Fatal(f"non-finite time_firstbyte {tok!r}")
    m = NUMBER.match(tok)
    if not m or not (m.group(2) or m.group(3)):
        raise Fatal(f"unparseable time_firstbyte {tok!r}")
    sign, ip, fp, ex = m.group(1), m.group(2) or b"", m.group(3) or b"", m.group(4)
    digits = int((ip + fp) or b"0")
    exp10 = (int(ex) if ex else 0) - len(fp) + 6
    if exp10 >= 0:
        v = digits * 10 ** exp10
    else:
        q, r = divmod(digits, 10 ** (-exp10))
        if r:
            raise Fatal(f"time_firstbyte {tok!r} is not integral in microseconds")
        v = q
    if sign == b"-" and v != 0:
        raise Fatal(f"negative time_firstbyte {tok!r}")
    if v >= 1 << 32:
        raise Fatal(f"time_firstbyte {tok!r} does not fit uint32")
    return v


def self_test():
    cases = {
        b"1.83E-4": 183, b"0.214821": 214821, b"12.77": 12770000, b"0": 0, b"0.0": 0,
        b"1.0E-6": 1, b"4294.967295": 4294967295, b"2E1": 20000000, b"-0.0": 0,
    }
    for tok, want in cases.items():
        got = micros(tok)
        if got != want:
            raise SystemExit(f"self-test failed: {tok!r} -> {got} (want {want})")
    for bad in (b"1.5E-7", b"4294.967296", b"-1.0E-6", b"abc", b".", b"-", b"", b"NaN", b"Infinity"):
        try:
            micros(bad)
        except Fatal:
            continue
        raise SystemExit(f"self-test failed: {bad!r} accepted")


class WorkerError(RuntimeError):
    pass


def rederive(args):
    # SystemExit inside a Pool worker would kill it and hang the pool;
    # re-raise as an ordinary exception so the parent fails loudly.
    try:
        return _rederive(args)
    except SystemExit as exc:
        raise WorkerError(str(exc)) from None


def _rederive(args):
    data_root, day, size = args
    src = os.path.join(data_root, "downloads", DATASET_ID, file_name(day))
    if os.path.getsize(src) != size:
        raise SystemExit(f"{src}: size mismatch")
    out = array.array("I")
    memo = {}
    rows = 0
    with gzip.open(src, "rb") as gz:
        reader = io.BufferedReader(gz, buffer_size=1 << 20)
        if reader.readline().rstrip(b"\n") != HEADER:
            raise SystemExit(f"{src}: header mismatch")
        for line in reader:
            rows += 1
            fields = line.rstrip(b"\n").split(b"\t")
            if len(fields) != 4:
                raise SystemExit(f"{src}: row {rows}: {len(fields)} fields")
            int(fields[0])
            tok = fields[3]
            if tok in memo:
                v = memo[tok]
            else:
                try:
                    v = micros(tok)
                except Fatal as exc:
                    raise SystemExit(f"{src}: row {rows}: {exc}")
                if len(memo) > 1_500_000:
                    memo.clear()
                memo[tok] = v
            out.append(v)
    if len(out) != rows:
        raise SystemExit(f"{src}: converted {len(out)} of {rows} rows")
    if sys.byteorder != "little":
        out.byteswap()
    raw = out.tobytes()
    return day, rows, len(raw), hashlib.sha256(raw).hexdigest()


def main() -> int:
    self_test()
    data_root, manifest_path = sys.argv[1], sys.argv[2]
    with open(manifest_path, "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    mseries = series[0]

    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path) as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    with open(os.path.join(data_root, "filtered", DATASET_ID, "build_stats.json")) as fh:
        stats = {d["day"]: d for d in json.load(fh)["days"]}
    if len(rows) != len(DAYS) or len(stats) != len(DAYS):
        raise SystemExit(f"expected {len(DAYS)} samples, index has {len(rows)}, stats {len(stats)}")

    by_day = {}
    total_bytes = 0
    total_values = 0
    hashes = set()
    for row in rows:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if row.get(key) != want:
                raise SystemExit(f"index row {row.get('sample_path')}: {key}={row.get(key)!r} != {want!r}")
        m = re.fullmatch(rf"samples/{DATASET_ID}/{SERIES_ID}/cache-t-(\d\d)\.bin", row["sample_path"])
        if not m:
            raise SystemExit(f"unexpected sample_path {row['sample_path']}")
        day = m.group(1)
        path = os.path.join(data_root, row["sample_path"])
        raw = open(path, "rb").read()
        if len(raw) != row["sample_size_bytes"] or len(raw) != 4 * row["value_count"]:
            raise SystemExit(f"{path}: size {len(raw)} disagrees with index")
        vals = array.array("I")
        vals.frombytes(raw)
        if sys.byteorder != "little":
            vals.byteswap()
        lo, hi = min(vals), max(vals)
        if lo != row["min"] or hi != row["max"]:
            raise SystemExit(f"{path}: min/max {lo}/{hi} != index {row['min']}/{row['max']}")
        distinct = len(set(vals))
        above = sum(1 for x in vals if x > 65535)
        if len(vals) < 1_000_000 or distinct < 1000 or lo == hi:
            raise SystemExit(f"{path}: degenerate sample (n={len(vals)} distinct={distinct})")
        if above < 0.01 * len(vals):
            raise SystemExit(f"{path}: only {above} values above 65535; uint32 width would be hollow")
        s = stats[day]
        if (s["distinct_values"], s["values_above_65535"], s["min"], s["max"], s["kept"]) != (
                distinct, above, lo, hi, len(vals)):
            raise SystemExit(f"{path}: build_stats disagree with stored values")
        sha = hashlib.sha256(raw).hexdigest()
        if sha != row["sha256"] or sha != s["sha256"]:
            raise SystemExit(f"{path}: sha256 disagrees with index/build_stats")
        if sha in hashes:
            raise SystemExit(f"{path}: duplicate sample")
        hashes.add(sha)
        by_day[day] = (len(raw), sha)
        total_bytes += len(raw)
        total_values += len(vals)
        print(f"{row['sample_path']}: n={len(vals)} min={lo} max={hi} distinct={distinct} >65535={above}")

    jobs = [(data_root, day, size) for day, size, _etag in DAYS]
    workers = max(1, min(len(jobs), (os.cpu_count() or 1), 7))
    with multiprocessing.get_context("fork").Pool(workers) as pool:
        results = pool.map(rederive, jobs, chunksize=1)
    for day, nrows, nbytes, sha in results:
        s = stats[day]
        if (nrows, 0) != (s["rows"], s["skipped_rows"]):
            raise SystemExit(f"day {day}: rows {nrows} != build_stats rows {s['rows']} or skipped rows != 0")
        if (nbytes, sha) != by_day[day]:
            raise SystemExit(f"day {day}: re-derived sample differs from stored sample")
        print(f"cache-t-{day}: re-derived byte-exact rows={nrows}")

    if mseries["sample_count"] != len(rows) or mseries["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes {mseries['sample_count']}/"
                         f"{mseries['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output exceeds 1,000,000,000 bytes")
    print(f"OK samples={len(rows)} values={total_values} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
