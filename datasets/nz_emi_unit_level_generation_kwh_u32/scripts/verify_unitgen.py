#!/usr/bin/env python3
"""Independent verifier for nz_emi_unit_level_generation_kwh_u32.

Does not import the build parser. Re-parses each local CSV with plain line
splitting (no csv module), derives the expected period count of each trading
day from the Pacific/Auckland zone length (zoneinfo; falls back to a statutory
rule table only if no tz database is installed), applies the same row policy
(drop and count Flow_Direction X rows, any flow other than I/X fatal; keep
Gen_Type F, drop and count Gen_Type I, anything else fatal; skip and count
blank cells inside TP1..TPn; non-blank beyond TPn fatal), packs values with
struct '<I', and compares byte-for-byte against the built samples. Also checks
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

DATASET_ID = "nz_emi_unit_level_generation_kwh_u32"
SERIES_ID = "unit_generation_kwh_u32"
FIRST_MONTH, LAST_MONTH = "200001", "202609"
# Whole months excluded because some cells carry non-zero kWh fractions (see README).
EXCLUDED_MONTHS = frozenset({"201609", "201711"})
HEADER = ("poc,unit_code,participant_code,gen_measure,flow_direction,gen_type,trading_date,"
          + ",".join(f"tp{i}" for i in range(1, 51)))
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]

try:
    from zoneinfo import ZoneInfo
    _NZ = ZoneInfo("Pacific/Auckland")
except Exception:  # pragma: no cover - environment without tzdata
    _NZ = None

_period_cache: dict = {}


def _sundays(y, m):
    return [dt.date(y, m, d) for d in range(1, 32)
            if (dt.date(y, m, 1) + dt.timedelta(d - 1)).month == m and dt.date(y, m, d).weekday() == 6]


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
        y = day.year
        if y <= 2006:
            start, end = _sundays(y, 10)[0], _sundays(y, 3)[2]
        elif y == 2007:
            start, end = _sundays(y, 9)[-1], _sundays(y, 3)[2]
        else:
            start, end = _sundays(y, 9)[-1], _sundays(y, 4)[0]
        n = 46 if day == start else 50 if day == end else 48
    _period_cache[day] = n
    return n


def cell_value(s: str, where: str) -> int:
    body = s
    if "." in s:
        body, frac = s.split(".", 1)
        if not frac or set(frac) != {"0"}:
            raise SystemExit(f"{where}: non-integral TP cell {s!r}")
    if not body.isdigit() or not body.isascii():
        raise SystemExit(f"{where}: non-numeric or negative TP cell {s!r}")
    v = int(body)
    if v >= 2**32:
        raise SystemExit(f"{where}: value outside uint32 {s!r}")
    return v


def rederive(path: Path, ym: str):
    text = path.read_bytes().decode("utf-8")
    if text.startswith("\ufeff"):
        text = text[1:]
    if '"' in text:
        raise SystemExit(f"{path.name}: quoted CSV fields not expected")
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if lines[0].lower() != HEADER:
        raise SystemExit(f"{path.name}: header mismatch")
    vals: list[int] = []
    kept = dropped = blanks = dropped_x = 0
    seen = set()
    for k, line in enumerate(lines[1:], start=2):
        f = line.split(",")
        where = f"{path.name}:{k}"
        if len(f) != 57:
            raise SystemExit(f"{where}: {len(f)} fields")
        if f[3] != "kWh" or f[4] not in ("I", "X"):
            raise SystemExit(f"{where}: measure/flow {f[3]!r}/{f[4]!r}")
        if f[5] not in ("F", "I"):
            raise SystemExit(f"{where}: Gen_Type {f[5]!r}")
        if f[1] == "STN" or not f[0] or not f[1]:
            raise SystemExit(f"{where}: unexpected POC/unit {f[0]!r}/{f[1]!r}")
        d = f[6]
        day = (dt.date(int(d[6:10]), int(d[3:5]), int(d[0:2])) if "/" in d
               else dt.date(int(d[0:4]), int(d[5:7]), int(d[8:10])))
        if day.strftime("%Y%m") != ym:
            raise SystemExit(f"{where}: date {d} not in {ym}")
        if f[4] == "X":
            dropped_x += 1
            continue
        key = (f[0], f[1], f[2], day)
        if key in seen:
            raise SystemExit(f"{where}: duplicate key")
        seen.add(key)
        if f[5] == "I":
            dropped += 1
            continue
        if f[5] != "F":
            raise SystemExit(f"{where}: Gen_Type {f[5]!r}")
        n = periods_for(day)
        tp = f[7:]
        if any(c != "" for c in tp[n:]):
            raise SystemExit(f"{where}: non-blank after TP{n}")
        for c in tp[:n]:
            if c == "":
                blanks += 1
            else:
                vals.append(cell_value(c, where))
        kept += 1
    return vals, kept, dropped, blanks, dropped_x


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
    months = [m for m in month_seq(FIRST_MONTH, LAST_MONTH) if m not in EXCLUDED_MONTHS]
    if sorted(sources) != months:
        raise SystemExit(f"sources.tsv does not cover {FIRST_MONTH}..{LAST_MONTH} minus {sorted(EXCLUDED_MONTHS)}")

    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    if [r.get("year_month") for r in rows] != months:
        raise SystemExit("index rows do not match the month sequence")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != [f"{m}.bin" for m in months]:
        raise SystemExit("sample directory contents differ from the expected month files")

    tot_vals = tot_bytes = tot_big = tot_dropped = tot_blanks = tot_x = 0
    gmax = 0
    shares, sizes, inside16 = [], [], []
    for r in rows:
        ym = r["year_month"]
        for k in INDEX_KEYS:
            if k not in r:
                raise SystemExit(f"{ym}: index missing {k}")
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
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
        vals, kept, dropped, blanks, dropped_x = rederive(csv_path, ym)
        expect = struct.pack(f"<{len(vals)}I", *vals)
        sample = (root / r["sample_path"]).read_bytes()
        if sample != expect:
            raise SystemExit(f"{ym}: sample bytes differ from independent re-derivation")
        if (r["value_count"] != len(vals) or r["sample_size_bytes"] != len(sample) or r["row_count"] != kept
                or r["dropped_non_f_rows"] != dropped or r["interior_blank_cells"] != blanks
                or r["dropped_flow_x_rows"] != dropped_x):
            raise SystemExit(f"{ym}: index counts wrong")
        if hashlib.sha256(sample).hexdigest() != r["sha256"]:
            raise SystemExit(f"{ym}: sample sha256 mismatch")
        vmin, vmax = min(vals), max(vals)
        if (vmin, vmax) != (r["min"], r["max"]):
            raise SystemExit(f"{ym}: index min/max mismatch")
        # Non-degeneracy: a month of fleet-wide unit metering must be varied and
        # not dominated by zeros (offline units) or a single value.
        distinct = len(set(vals))
        zeros = vals.count(0) / len(vals)
        if len(vals) < 40_000 or distinct < 1_000 or vmax <= 0 or zeros > 0.75:
            raise SystemExit(f"{ym}: degenerate sample n={len(vals)} distinct={distinct} "
                             f"max={vmax} zero_share={zeros:.3f}")
        # Blank cells inside a trading day are skipped; they must stay rare.
        if blanks > 0.01 * (len(vals) + blanks):
            raise SystemExit(f"{ym}: {blanks} interior blank cells (>1%)")
        big = sum(1 for v in vals if v > 65535)
        if big != r["count_gt_65535"]:
            raise SystemExit(f"{ym}: uint16-overflow count mismatch")
        if big == 0:
            inside16.append(ym)
        shares.append(big / len(vals))
        sizes.append(len(vals))
        gmax = max(gmax, vmax)
        tot_vals += len(vals)
        tot_bytes += len(sample)
        tot_big += big
        tot_dropped += dropped
        tot_blanks += blanks
        tot_x += dropped_x
        print(f"ok {ym} rows={kept} dropped_I={dropped} dropped_X={dropped_x} blanks={blanks} values={len(vals)} "
              f"distinct={distinct} max={vmax} zero={100 * zeros:.1f}% gt_u16={big} ({100 * big / len(vals):.2f}%)")

    hashes = [r["sha256"] for r in rows]
    if len(set(hashes)) != len(hashes):
        raise SystemExit("duplicate sample payloads")
    if tot_big / tot_vals < 0.01:
        raise SystemExit("hollow uint32: under 1% of values exceed 65535")
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != tot_bytes:
        raise SystemExit(f"manifest totals sample_count={ser['sample_count']} total_size_bytes="
                         f"{ser['total_size_bytes']} but realized {len(rows)} / {tot_bytes}")
    shares.sort()
    sizes.sort()
    print(json.dumps({
        "samples": len(rows), "values": tot_vals, "bytes": tot_bytes,
        "median_sample_values": sizes[len(sizes) // 2],
        "global_max": gmax, "global_count_gt_65535": tot_big,
        "global_share_gt_65535": round(tot_big / tot_vals, 6),
        "per_sample_share_gt_65535": {"min": round(shares[0], 6),
                                      "median": round(shares[len(shares) // 2], 6),
                                      "max": round(shares[-1], 6)},
        "months_fully_inside_uint16": inside16,
        "dropped_gen_type_I_rows": tot_dropped,
        "interior_blank_cells": tot_blanks,
        "dropped_flow_x_rows": tot_x,
        "dst_source": "zoneinfo Pacific/Auckland" if _NZ is not None else "statutory rule fallback",
    }, sort_keys=True))
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
