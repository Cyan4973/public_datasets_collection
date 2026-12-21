#!/usr/bin/env python3
"""Independent verifier for nz_emi_metered_reactive_power_net_kvarh_i32.

Does not import the build parser. Re-parses each local CSV with plain line
splitting (no csv module), derives the expected period count of each trading
day from the Pacific/Auckland zone length (zoneinfo; falls back to the
statutory rule only if no tz database is installed), packs values with
struct '<i', and compares byte-for-byte against the built samples. Also checks
the index schema, manifest totals, month coverage and non-degeneracy.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nz_emi_metered_reactive_power_net_kvarh_i32"
SERIES_ID = "reactive_power_net_kvarh_i32"
FIRST_MONTH, LAST_MONTH = "201210", "202611"
HEADER = ("poc,nwk_code,generation_type,trader,unit_measure,flow_direction,status,trading_date,"
          + ",".join(f"tp{i}" for i in range(1, 51)))
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]

try:
    from zoneinfo import ZoneInfo
    _NZ = ZoneInfo("Pacific/Auckland")
except Exception:  # pragma: no cover - environment without tzdata
    _NZ = None

_period_cache: dict = {}


def periods_for(day: dt.date) -> int:
    if day in _period_cache:
        return _period_cache[day]
    if _NZ is not None:
        a = dt.datetime(day.year, day.month, day.day, tzinfo=_NZ).astimezone(dt.timezone.utc)
        nxt = day + dt.timedelta(days=1)
        b = dt.datetime(nxt.year, nxt.month, nxt.day, tzinfo=_NZ).astimezone(dt.timezone.utc)
        secs = (b - a).total_seconds()
        if secs % 1800:
            raise SystemExit(f"odd NZ day length {secs}s on {day}")
        n = int(secs // 1800)
    else:
        # Statutory rule since 2008: last Sunday of September / first Sunday of April.
        last_sun_sep = max(dt.date(day.year, 9, d) for d in range(24, 31) if dt.date(day.year, 9, d).weekday() == 6)
        first_sun_apr = min(dt.date(day.year, 4, d) for d in range(1, 8) if dt.date(day.year, 4, d).weekday() == 6)
        n = 46 if day == last_sun_sep else 50 if day == first_sun_apr else 48
    _period_cache[day] = n
    return n


def cell_value(s: str, where: str) -> int:
    body = s
    if "." in s:
        body, frac = s.split(".", 1)
        if not frac or set(frac) != {"0"}:
            raise SystemExit(f"{where}: non-integral TP cell {s!r}")
    neg = body.startswith("-")
    digits = body[1:] if neg else body
    if not digits.isdigit() or not digits.isascii():
        raise SystemExit(f"{where}: non-numeric TP cell {s!r}")
    v = -int(digits) if neg else int(digits)
    if not -2**31 <= v < 2**31:
        raise SystemExit(f"{where}: value outside int32 {s!r}")
    return v


def rederive(path: Path, ym: str):
    text = path.read_bytes().decode("utf-8")
    if '"' in text:
        raise SystemExit(f"{path.name}: quoted CSV fields not expected")
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if lines[0].lower() != HEADER:
        raise SystemExit(f"{path.name}: header mismatch")
    vals: list[int] = []
    for k, line in enumerate(lines[1:], start=2):
        f = line.split(",")
        where = f"{path.name}:{k}"
        if len(f) != 58:
            raise SystemExit(f"{where}: {len(f)} fields")
        if f[4] != "kVArh" or f[5] != "N":
            raise SystemExit(f"{where}: unit/flow {f[4]!r}/{f[5]!r}")
        if f[6] not in ("F", "I"):
            raise SystemExit(f"{where}: status {f[6]!r}")
        d = f[7]
        day = (dt.date(int(d[6:10]), int(d[3:5]), int(d[0:2])) if "/" in d
               else dt.date(int(d[0:4]), int(d[5:7]), int(d[8:10])))
        if day.strftime("%Y%m") != ym:
            raise SystemExit(f"{where}: date {d} not in {ym}")
        n = periods_for(day)
        tp = f[8:]
        if any(c == "" for c in tp[:n]):
            raise SystemExit(f"{where}: blank inside TP1..TP{n}")
        if any(c != "" for c in tp[n:]):
            raise SystemExit(f"{where}: non-blank after TP{n}")
        vals.extend(cell_value(c, where) for c in tp[:n])
    return vals, len(lines) - 1


def month_seq(a: str, b: str):
    y, m = int(a[:4]), int(a[4:])
    out = []
    while f"{y:04d}{m:02d}" <= b:
        out.append(f"{y:04d}{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root, recipe = Path(a.data_root), Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    ser = series[0]

    sources = {}
    with (recipe / "sources.tsv").open() as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            r = dict(zip(head, line.rstrip("\n").split("\t")))
            sources[r["year_month"]] = r
    months = month_seq(FIRST_MONTH, LAST_MONTH)
    if sorted(sources) != months:
        raise SystemExit("sources.tsv does not cover 201210..202611 contiguously")

    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    if [r.get("year_month") for r in rows] != months:
        raise SystemExit("index rows do not match the month sequence")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != [f"{m}.bin" for m in months]:
        raise SystemExit("sample directory contents differ from the expected month files")

    tot_vals = tot_bytes = 0
    gmin, gmax, gbig = 2**31, -2**31, 0
    shares = []
    inside16 = []
    for r in rows:
        ym = r["year_month"]
        for k in INDEX_KEYS:
            if k not in r:
                raise SystemExit(f"{ym}: index missing {k}")
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
               "endianness": "little", "element_size_bytes": 4,
               "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{ym}.bin"}
        for k, v in exp.items():
            if r[k] != v:
                raise SystemExit(f"{ym}: index {k}={r[k]!r}, expected {v!r}")
        src = sources[ym]
        csv_path = root / "downloads" / DATASET_ID / "csv" / src["filename"]
        raw = csv_path.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            raise SystemExit(f"{ym}: source size changed")
        if src["content_md5_b64"] and hashlib.md5(raw).digest() != base64.b64decode(src["content_md5_b64"]):
            raise SystemExit(f"{ym}: source Content-MD5 mismatch")
        if hashlib.sha256(raw).hexdigest() != r["source_sha256"]:
            raise SystemExit(f"{ym}: source sha256 differs from index")
        vals, nrows = rederive(csv_path, ym)
        expect = struct.pack(f"<{len(vals)}i", *vals)
        sample = (root / r["sample_path"]).read_bytes()
        if sample != expect:
            raise SystemExit(f"{ym}: sample bytes differ from independent re-derivation")
        if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(sample) or r["row_count"] != nrows:
            raise SystemExit(f"{ym}: index counts wrong")
        if hashlib.sha256(sample).hexdigest() != r["sha256"]:
            raise SystemExit(f"{ym}: sample sha256 mismatch")
        vmin, vmax = min(vals), max(vals)
        if (vmin, vmax) != (r["min"], r["max"]):
            raise SystemExit(f"{ym}: index min/max mismatch")
        # Non-degeneracy: a month of grid-wide reactive metering must be varied,
        # signed and not dominated by zeros or a single value.
        distinct = len(set(vals))
        zeros = vals.count(0) / len(vals)
        if len(vals) < 100_000 or distinct < 2_000 or vmin >= 0 or vmax <= 0 or zeros > 0.25:
            raise SystemExit(f"{ym}: degenerate sample n={len(vals)} distinct={distinct} "
                             f"min={vmin} max={vmax} zero_share={zeros:.3f}")
        big = sum(1 for v in vals if abs(v) > 32767)
        if big != r["count_abs_gt_32767"]:
            raise SystemExit(f"{ym}: int16-overflow count mismatch")
        if big == 0:
            inside16.append(ym)
        shares.append(big / len(vals))
        gmin, gmax, gbig = min(gmin, vmin), max(gmax, vmax), gbig + big
        tot_vals += len(vals)
        tot_bytes += len(sample)
        print(f"ok {ym} rows={nrows} values={len(vals)} distinct={distinct} min={vmin} max={vmax} "
              f"gt_i16={big} ({100 * big / len(vals):.3f}%)")

    hashes = [r["sha256"] for r in rows]
    if len(set(hashes)) != len(hashes):
        raise SystemExit("duplicate sample payloads")
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != tot_bytes:
        raise SystemExit(f"manifest totals sample_count={ser['sample_count']} total_size_bytes="
                         f"{ser['total_size_bytes']} but realized {len(rows)} / {tot_bytes}")
    shares.sort()
    print(json.dumps({
        "samples": len(rows), "values": tot_vals, "bytes": tot_bytes,
        "global_min": gmin, "global_max": gmax, "global_count_abs_gt_32767": gbig,
        "global_share_abs_gt_32767": round(gbig / tot_vals, 6),
        "per_sample_share_abs_gt_32767": {"min": round(shares[0], 6),
                                          "median": round(shares[len(shares) // 2], 6),
                                          "max": round(shares[-1], 6)},
        "months_fully_inside_int16": inside16,
        "dst_source": "zoneinfo Pacific/Auckland" if _NZ is not None else "statutory rule fallback",
    }, sort_keys=True))
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
