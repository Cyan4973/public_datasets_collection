#!/usr/bin/env python3
"""Independently re-derive and check the AEMO dispatch RRP samples.

Usage: verify_rrp.py --recipe-dir DIR --data-root DIR

Separate code path from aemo_rrp.py: lines are split with a local quote-aware
splitter (not the csv module), timestamps are handled as text with integer
minute arithmetic, and the selection/dedup rules are re-implemented:
INTERVENTION == "0"; SETTLEMENTDATE in (month_start, next_month_start];
dedupe (SETTLEMENTDATE, REGIONID) keeping the greatest (LASTCHANGED, RUNNO);
sort by SETTLEMENTDATE. Gaps are counted, never filled.

Fails on: wrong sample/region/month coverage, byte mismatch with the
re-derivation, index field mismatch, manifest count/size mismatch, non-finite
values, values outside the NEM floor/cap domain, fewer than 1,000 values,
constant or near-constant samples.
"""
from __future__ import annotations

import argparse
import calendar
import collections
import hashlib
import json
import math
import struct
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "aemo_nem_dispatch_regional_rrp_f64"
SERIES_ID = "aemo_nem_dispatch_rrp_f64"
REGIONS = ["NSW1", "QLD1", "SA1", "TAS1", "VIC1"]
PRICE_FLOOR = -1000.0
PRICE_CEILING = 30000.0  # sanity bound well above every indexed NEM market price cap in 2015-2026


def split_line(line: str) -> list[str]:
    out, cur, quoted = [], [], False
    for ch in line:
        if ch == '"':
            quoted = not quoted
        elif ch == "," and not quoted:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def minutes(stamp: str) -> int:
    # "YYYY/MM/DD HH:MM:SS" -> minutes since 1970-01-01 (seconds must be 00)
    y, mo, d = int(stamp[0:4]), int(stamp[5:7]), int(stamp[8:10])
    hh, mm, ss = int(stamp[11:13]), int(stamp[14:16]), int(stamp[17:19])
    if ss != 0 or stamp[4] != "/" or stamp[13] != ":":
        raise SystemExit(f"unexpected timestamp {stamp!r}")
    days = calendar.timegm((y, mo, d, 0, 0, 0)) // 86400
    return days * 1440 + hh * 60 + mm


def rederive(zip_path: Path, month: str) -> dict[str, list[tuple[int, float]]]:
    y, m = int(month[:4]), int(month[4:])
    lo = calendar.timegm((y, m, 1, 0, 0, 0)) // 60
    hi = lo + calendar.monthrange(y, m)[1] * 1440
    best: dict[tuple[int, str], tuple[str, int, float]] = {}
    with zipfile.ZipFile(zip_path) as zf:
        (name,) = zf.namelist()
        cols = None
        with zf.open(name) as fh:
            for raw in fh:
                line = raw.decode("ascii").rstrip("\r\n")
                if not line.startswith(("I,DISPATCH,PRICE,", "D,DISPATCH,PRICE,")):
                    continue
                f = split_line(line)
                if f[0] == "I":
                    cols = {c: i for i, c in enumerate(f)}
                    continue
                if f[cols["INTERVENTION"]] != "0":
                    continue
                t = minutes(f[cols["SETTLEMENTDATE"]])
                if not (lo < t <= hi):
                    continue
                region = f[cols["REGIONID"]]
                value = float(f[cols["RRP"]])
                rank = (f[cols["LASTCHANGED"]], int(f[cols["RUNNO"]]))
                key = (t, region)
                if key not in best or rank > best[key][:2]:
                    best[key] = (rank[0], rank[1], value)
    out: dict[str, list[tuple[int, float]]] = collections.defaultdict(list)
    for (t, region), (_lc, _rn, value) in best.items():
        out[region].append((t, value))
    for region in out:
        out[region].sort()
    return out, hi - lo


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()
    root = args.data_root
    resources = [l.split("\t") for l in (args.recipe_dir / "scripts" / "resources.tsv").read_text().splitlines()
                 if l and not l.startswith("#")]
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_key = {(r["month"], r["region_id"]): r for r in rows}
    expected_keys = {(res[0], reg) for res in resources for reg in REGIONS}
    if len(rows) != len(by_key) or set(by_key) != expected_keys:
        raise SystemExit(f"index coverage mismatch: rows={len(rows)} expected={len(expected_keys)}")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        raise SystemExit("sample directory does not match the index")

    total_values = total_bytes = total_missing = 0
    worst_mode = 0.0
    for res in resources:
        month, upstream = res[0], res[1]
        derived, span_min = rederive(root / "downloads" / DATASET_ID / upstream.replace("#", "_"), month)
        expected_n = span_min // 5
        for region in REGIONS:
            row = by_key[(month, region)]
            series = derived.get(region, [])
            payload = struct.pack(f"<{len(series)}d", *(v for _, v in series))
            path = root / row["sample_path"]
            data = path.read_bytes()
            if data != payload:
                raise SystemExit(f"{path}: bytes differ from independent re-derivation")
            n = len(data) // 8
            vals = struct.unpack(f"<{n}d", data)
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": n,
                "expected_intervals": expected_n, "missing_intervals": expected_n - n,
                "min": min(vals), "max": max(vals), "distinct_values": len(set(vals)),
                "sha256": hashlib.sha256(data).hexdigest(), "source_resource": upstream,
            }
            for k, v in checks.items():
                if row.get(k) != v:
                    raise SystemExit(f"{path}: index {k}={row.get(k)!r} expected {v!r}")
            if n < 1000:
                raise SystemExit(f"{path}: only {n} values")
            if any(not math.isfinite(v) or v < PRICE_FLOOR or v > PRICE_CEILING for v in vals):
                raise SystemExit(f"{path}: value outside [{PRICE_FLOOR}, {PRICE_CEILING}] or non-finite")
            if any(b[0] <= a[0] for a, b in zip(series, series[1:])):
                raise SystemExit(f"{path}: timestamps not strictly increasing")
            mode_frac = collections.Counter(vals).most_common(1)[0][1] / n
            worst_mode = max(worst_mode, mode_frac)
            if checks["distinct_values"] < 50 or mode_frac > 0.9:
                raise SystemExit(f"{path}: degenerate (distinct={checks['distinct_values']} mode={mode_frac:.3f})")
            total_values += n
            total_bytes += len(data)
            total_missing += expected_n - n

    manifest = tomllib.loads((args.recipe_dir / "manifest.toml").read_text())
    (series_cfg,) = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if series_cfg["sample_count"] != len(rows) or series_cfg["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest mismatch: sample_count={series_cfg['sample_count']} vs {len(rows)}, "
                         f"total_size_bytes={series_cfg['total_size_bytes']} vs {total_bytes}")
    print(f"verify=ok samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"missing_intervals={total_missing} worst_mode_fraction={worst_mode:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
