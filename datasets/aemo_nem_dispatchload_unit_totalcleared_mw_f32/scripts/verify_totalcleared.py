#!/usr/bin/env python3
"""Independently re-derive and check the AEMO DISPATCHLOAD TOTALCLEARED samples.

Usage: verify_totalcleared.py --recipe-dir DIR --data-root DIR

Separate code path from build_totalcleared.py: raw byte lines are split on ','
(after checking the quoted timestamp fields carry no embedded comma, by
requiring every row to have exactly the header's field count), timestamps are
converted with integer minute arithmetic, and dedup uses append-then-sort
instead of fixed slots. Same rules: INTERVENTION == "0"; SETTLEMENTDATE in
(month_start, next_month_start]; per (SETTLEMENTDATE, DUID) keep the greatest
(LASTCHANGED, RUNNO); blank TOTALCLEARED is a missing interval (never filled);
order by SETTLEMENTDATE; drop DUID-months whose stored float32 values are all
identical.

Fails on: sample set differing from the re-derived non-constant DUID-month set,
byte mismatch, index field mismatch, manifest count/size mismatch, non-finite
values, values outside [-3000, 3000] MW, non-increasing timestamps, constant
samples, a corpus-level degenerate mix (too few samples or months), or
dropped-constant counts disagreeing with filtered/<id>/ingest_stats.json.
"""
from __future__ import annotations

import argparse
import array
import calendar
import collections
import hashlib
import json
import math
import struct
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "aemo_nem_dispatchload_unit_totalcleared_mw_f32"
SERIES_ID = "aemo_nem_dispatch_unit_totalcleared_mw_f32"
MW_ABS_MAX = 3000.0  # sanity bound; the largest NEM units are ~750-850 MW
I_PREFIX = b"I,DISPATCH,UNIT_SOLUTION,"
D_PREFIX = b"D,DISPATCH,UNIT_SOLUTION,"


def minutes(stamp: bytes) -> int:
    s = stamp.strip(b'"').decode("ascii")
    if len(s) != 19 or s[4] != "/" or s[7] != "/" or s[13] != ":" or s[17:19] != "00":
        raise SystemExit(f"unexpected timestamp {s!r}")
    days = calendar.timegm((int(s[0:4]), int(s[5:7]), int(s[8:10]), 0, 0, 0)) // 86400
    return days * 1440 + int(s[11:13]) * 60 + int(s[14:16])


def rederive(zip_paths: list[Path], month: str) -> tuple[dict[str, list[tuple[int, float]]], int, int]:
    y, m = int(month[:4]), int(month[4:])
    lo = calendar.timegm((y, m, 1, 0, 0, 0)) // 60
    hi = lo + calendar.monthrange(y, m)[1] * 1440
    acc: dict[bytes, tuple[array.array, array.array, array.array]] = {}
    tcache: dict[bytes, int] = {}
    for zp in zip_paths:
        with zipfile.ZipFile(zp) as zf:
            (name,) = zf.namelist()
            cols = None
            with zf.open(name) as fh:
                for raw in fh:
                    if raw.startswith(D_PREFIX):
                        f = raw.rstrip(b"\r\n").split(b",")
                        if len(f) != ncols:
                            raise SystemExit(f"{zp}: field count {len(f)} != {ncols} (embedded comma?)")
                        if f[c_int] != b"0":
                            continue
                        t = tcache.get(f[c_sd])
                        if t is None:
                            t = tcache[f[c_sd]] = minutes(f[c_sd])
                        if not (lo < t <= hi):
                            continue
                        if (t - lo) % 5:
                            raise SystemExit(f"{zp}: off-grid time {f[c_sd]!r}")
                        lc = f[c_lc].strip(b'"')
                        # rank: LASTCHANGED digits then RUNNO, packed in one int64
                        rank = int(lc[0:4] + lc[5:7] + lc[8:10] + lc[11:13] + lc[14:16] + lc[17:19]) * 1000 + int(f[c_run])
                        tc = f[c_tc].strip()
                        duid = f[c_duid]
                        a = acc.get(duid)
                        if a is None:
                            a = acc[duid] = (array.array("l"), array.array("q"), array.array("d"))
                        a[0].append((t - lo) // 5)
                        a[1].append(rank)
                        a[2].append(float(tc) if tc else math.nan)
                    elif raw.startswith(I_PREFIX):
                        names = raw.rstrip(b"\r\n").decode("ascii").split(",")
                        cols = {c: i for i, c in enumerate(names)}
                        ncols = len(names)
                        c_sd, c_run, c_duid = cols["SETTLEMENTDATE"], cols["RUNNO"], cols["DUID"]
                        c_int, c_tc, c_lc = cols["INTERVENTION"], cols["TOTALCLEARED"], cols["LASTCHANGED"]
    out: dict[str, list[tuple[int, float]]] = {}
    for duid, (ts, ranks, vals) in acc.items():
        order = sorted(range(len(ts)), key=lambda i: (ts[i], ranks[i]))
        series = []
        for j, i in enumerate(order):
            if j + 1 < len(order) and ts[order[j + 1]] == ts[i]:
                continue  # a later-ranked row for the same interval wins
            if not math.isnan(vals[i]):
                series.append((ts[i], vals[i]))
        out[duid.decode("ascii")] = series
    return out, (hi - lo) // 5, len(acc)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()
    root = args.data_root
    months: dict[str, list[str]] = collections.OrderedDict()
    for line in (args.recipe_dir / "scripts" / "resources.tsv").read_text().splitlines():
        if line and not line.startswith("#"):
            f = line.split("\t")
            months.setdefault(f[0], []).append(f[2])
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_key = {(r["month"], r["duid"]): r for r in rows}
    if len(by_key) != len(rows):
        raise SystemExit("duplicate (month, duid) rows in the index")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        raise SystemExit("sample directory does not match the index")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    stats_by_month = {m["month"]: m for m in stats["months"]}

    total_values = total_bytes = total_dropped = total_zero = 0
    seen = set()
    for month, upstreams in months.items():
        zps = [root / "downloads" / DATASET_ID / u.replace("#", "_") for u in upstreams]
        derived, expected_n, n_duids = rederive(zps, month)
        dropped = 0
        for duid, series in sorted(derived.items()):
            vals32 = array.array("f", (v for _, v in series))
            if len(set(vals32)) < 2:
                dropped += 1
                if (month, duid) in by_key:
                    raise SystemExit(f"{month} {duid}: constant DUID-month present in the index")
                continue
            row = by_key.get((month, duid))
            if row is None:
                raise SystemExit(f"{month} {duid}: non-constant DUID-month missing from the index")
            seen.add((month, duid))
            payload = struct.pack(f"<{len(series)}f", *(v for _, v in series))
            path = root / row["sample_path"]
            data = path.read_bytes()
            if data != payload:
                raise SystemExit(f"{path}: bytes differ from independent re-derivation")
            n = len(data) // 4
            vals = struct.unpack(f"<{n}f", data)
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                "bit_width": 32, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": n,
                "expected_intervals": expected_n, "missing_intervals": expected_n - n,
                "min": min(vals), "max": max(vals), "distinct_values": len(set(vals)),
                "zero_count": sum(1 for v in vals if v == 0.0),
                "sha256": hashlib.sha256(data).hexdigest(), "source_resources": upstreams,
            }
            for k, v in checks.items():
                if row.get(k) != v:
                    raise SystemExit(f"{path}: index {k}={row.get(k)!r} expected {v!r}")
            if any(not math.isfinite(v) or abs(v) > MW_ABS_MAX for v in vals):
                raise SystemExit(f"{path}: value outside [-{MW_ABS_MAX}, {MW_ABS_MAX}] MW or non-finite")
            if any(b[0] <= a[0] for a, b in zip(series, series[1:])):
                raise SystemExit(f"{path}: timestamps not strictly increasing")
            total_values += n
            total_bytes += len(data)
            total_zero += checks["zero_count"]
        ms = stats_by_month[month]
        if ms.get("dropped_constant", 0) != dropped or ms["duids_seen"] != n_duids:
            raise SystemExit(f"{month}: dropped_constant {ms.get('dropped_constant')} vs {dropped}, "
                             f"duids_seen {ms['duids_seen']} vs {n_duids}")
        total_dropped += dropped
        print(f"month={month} duids={n_duids} samples={n_duids - dropped} dropped_constant={dropped}", flush=True)
    if seen != set(by_key):
        raise SystemExit(f"index rows without a re-derived source: {sorted(set(by_key) - seen)[:5]}")
    if len(rows) < 1000 or len({r['month'] for r in rows}) != len(months):
        raise SystemExit(f"degenerate output: samples={len(rows)} months={len({r['month'] for r in rows})}")
    manifest = tomllib.loads((args.recipe_dir / "manifest.toml").read_text())
    (series_cfg,) = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if series_cfg["sample_count"] != len(rows) or series_cfg["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest mismatch: sample_count={series_cfg['sample_count']} vs {len(rows)}, "
                         f"total_size_bytes={series_cfg['total_size_bytes']} vs {total_bytes}")
    print(f"verify=ok samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"dropped_constant={total_dropped} zero_fraction={total_zero / total_values:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
