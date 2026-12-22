#!/usr/bin/env python3
"""Independent verifier for meteofrance_sim2_daily_soil_wetness_index_milli_u16.

Re-derives every sample from the local gz files with a separate code path
(zlib streaming + text split on all 29 fields + decimal.Decimal), compares it
value by value with the stored sample, and checks the index, manifest totals,
grid/calendar structure, the 0.001 lattice and non-degeneracy.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from decimal import Decimal
from pathlib import Path

DATASET_ID = "meteofrance_sim2_daily_soil_wetness_index_milli_u16"
SERIES_ID = "sim2_swi_milli_i16"
HEADER = ("LAMBX;LAMBY;DATE;PRENEI;PRELIQ;T;FF;Q;DLI;SSI;HU;EVAP;ETP;PE;SWI;SSWI_10J;DRAINC;RUNC;"
          "RESR_NEIGE;RESR_NEIGE6;HTEURNEIGE;HTEURNEIGE6;HTEURNEIGEX;SNOW_FRAC;ECOULEMENT;WG_RACINE;"
          "WGI_RACINE;TINF_H;TSUP_H").split(";")
CELLS = 9892
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def iter_text_lines(path: Path):
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    rest = ""
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(4 << 20)
            if not chunk:
                break
            text = rest + d.decompress(chunk).decode("ascii")
            parts = text.split("\n")
            rest = parts.pop()
            yield from parts
            if d.eof and d.unused_data:
                fail(f"{path.name}: trailing data after gzip member")
    text = rest + d.flush().decode("ascii")
    parts = text.split("\n")
    if parts and parts[-1] == "":
        parts.pop()
    yield from parts


def milli(tok: str, memo: dict) -> int:
    v = memo.get(tok)
    if v is None:
        body = tok[1:] if tok.startswith("-") else tok
        if not body or not body[0].isdigit() or "e" in tok.lower() or "+" in tok or "-" in body:
            fail(f"SWI token {tok!r} is blank, '+'-signed, double-signed or exponent form")
        if "." in tok and len(tok.split(".")[1]) > 3:
            fail(f"SWI token {tok!r} has more than 3 decimals")
        q = Decimal(tok) * 1000
        if q != q.to_integral_value():
            fail(f"SWI token {tok!r} is off the 0.001 lattice")
        v = int(q)
        if not -1000 <= v <= 5000:
            fail(f"SWI token {tok!r} outside plausible milli range [-1000, 5000] (int16-safe)")
        memo[tok] = v
    return v


def rederive(path: Path, year: int) -> tuple[list[int], tuple, dict]:
    days_in_year = 366 if calendar.isleap(year) else 365
    it = iter_text_lines(path)
    hdr = next(it).rstrip("\r").split(";")
    if hdr != HEADER:
        fail(f"{path.name}: header differs")
    swi = hdr.index("SWI")
    vals: list[int] = []
    memo: dict = {}
    per_cell: dict[tuple, list[str]] = {}
    order: list[tuple] = []
    ndec = [0, 0, 0, 0]
    for line in it:
        f = line.rstrip("\r").split(";")
        if len(f) != 29:
            fail(f"{path.name}: row with {len(f)} fields")
        key = (int(f[0]), int(f[1]))
        if not order or order[-1] != key:
            if key in per_cell:
                fail(f"{path.name}: cell {key} rows not contiguous")
            per_cell[key] = []
            order.append(key)
        per_cell[key].append(f[2])
        tok = f[swi]
        vals.append(milli(tok, memo))
        ndec[len(tok.split(".")[1]) if "." in tok else 0] += 1
    if len(order) != CELLS:
        fail(f"{path.name}: {len(order)} cells, expected {CELLS}")
    first = None
    for key in order:
        ds = per_cell[key]
        if len(ds) != days_in_year:
            fail(f"{path.name}: cell {key} has {len(ds)} days")
        if first is None:
            import datetime as dt
            base = dt.date(year, 1, 1)
            first = [(base + dt.timedelta(days=i)).strftime("%Y%m%d") for i in range(days_in_year)]
        if ds != first:
            fail(f"{path.name}: cell {key} dates are not the consecutive calendar year")
    return vals, tuple(sorted(order)), {"decimals": ndec}


def md5_check(path: Path, etag: str) -> bool:
    data_parts = []
    h = hashlib.md5()
    if "-" not in etag:
        with path.open("rb") as fh:
            while c := fh.read(8 << 20):
                h.update(c)
        return h.hexdigest() == etag
    with path.open("rb") as fh:
        while c := fh.read(8 << 20):
            data_parts.append(hashlib.md5(c).digest())
    return f"{hashlib.md5(b''.join(data_parts)).hexdigest()}-{len(data_parts)}" == etag


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--sources", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_root
    src_rows = [l.split("\t") for l in a.sources.read_text().splitlines()[1:] if l.strip()]
    years = [int(r[0]) for r in src_rows]
    manifest = tomllib.loads(a.manifest.read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series sim2_swi_milli_i16")
    ser = series[0]
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    if len(rows) != len(years):
        fail(f"index has {len(rows)} rows, sources {len(years)}")
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.iterdir())
    if on_disk != sorted(f"QUOT_SIM2_{y}.bin" for y in years):
        fail(f"sample directory contents differ from pinned years: {on_disk}")
    total_bytes = 0
    total_vals = 0
    digests = set()
    grid = None
    for (year, key, size, etag, _lm), row in zip(src_rows, rows):
        year = int(year)
        for k in INDEX_KEYS:
            if k not in row:
                fail(f"index row {year} lacks {k}")
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
               "endianness": "little", "element_size_bytes": 2,
               "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/QUOT_SIM2_{year}.bin"}
        for k, v in exp.items():
            if row[k] != v:
                fail(f"index row {year}: {k}={row[k]!r} expected {v!r}")
        gz = root / "downloads" / DATASET_ID / f"QUOT_SIM2_{year}.csv.gz"
        if gz.stat().st_size != int(size):
            fail(f"{gz.name}: size differs from pin")
        if not md5_check(gz, etag):
            fail(f"{gz.name}: ETag differs from pin")
        raw = (root / row["sample_path"]).read_bytes()
        n = len(raw) // 2
        if len(raw) != row["sample_size_bytes"] or n != row["value_count"]:
            fail(f"{year}: index size/value_count mismatch")
        stored = list(struct.unpack(f"<{n}h", raw))
        vals, cells, info = rederive(gz, year)
        if stored != vals:
            bad = next(i for i, (x, y) in enumerate(zip(stored, vals)) if x != y) if len(stored) == len(vals) else -1
            fail(f"{year}: stored sample differs from re-derivation (first diff at {bad})")
        if grid is None:
            grid = cells
        elif cells != grid:
            fail(f"{year}: SAFRAN cell set differs from {years[0]}")
        lo, hi, distinct = min(vals), max(vals), len(set(vals))
        if distinct < 500 or hi - lo < 500:
            fail(f"{year}: degenerate sample (distinct={distinct}, span={hi - lo})")
        if row.get("min") != lo or row.get("max") != hi:
            fail(f"{year}: index min/max differ from stored values")
        frac3 = info["decimals"][3] / n
        if frac3 < 0.80:
            fail(f"{year}: three-decimal fraction {frac3:.3f} < 0.80 (precision regime change)")
        dg = hashlib.sha256(raw).hexdigest()
        if dg != row.get("sha256"):
            fail(f"{year}: sha256 differs from index")
        if dg in digests:
            fail(f"{year}: duplicate sample")
        digests.add(dg)
        total_bytes += len(raw)
        total_vals += n
        neg = sum(1 for v in vals if v < 0)
        if neg != row.get("negative_values"):
            fail(f"{year}: negative count {neg} != index {row.get('negative_values')}")
        if neg > n // 100:
            fail(f"{year}: {neg} negative values (> 1%): not the expected rare sub-wilting-point excursions")
        print(f"verified year={year} values={n} cells={len(cells)} min={lo} max={hi} neg={neg} distinct={distinct} "
              f"decimals={info['decimals']}")
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    if total_vals < 10000 or sorted(r["value_count"] for r in rows)[len(rows) // 2] < 1000:
        fail("below repository floors")
    print(f"VERIFY OK samples={len(rows)} values={total_vals} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
