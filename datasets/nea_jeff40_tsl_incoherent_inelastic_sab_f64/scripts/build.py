#!/usr/bin/env python3
"""Build JEFF-4.0 TSL MF7/MT4 first-temperature S(alpha,beta) float64 samples.

Streams the 128 pinned top-level `tsl_<element>_<material>.jeff` members of
JEFF40-Evaluations-TSL.zip with zipfile (nothing is extracted to disk), keeps
LLN=0 / LASYM=0 tables, drops byte-identical duplicate tables (first member in
sorted order wins), and writes one little-endian IEEE-754 binary64 sample per
retained member.
"""
from __future__ import annotations

import argparse
import array
import concurrent.futures
import hashlib
import json
import os
import struct
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import endf_tsl  # noqa: E402

DATASET_ID = "nea_jeff40_tsl_incoherent_inelastic_sab_f64"
SERIES_ID = "jeff40_tsl_mf7_mt4_sab_first_temperature_f64"


def load_members(path: Path) -> list[str]:
    names = [line.strip() for line in path.read_text(encoding="ascii").splitlines() if line.strip()]
    if names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit("expected member list must be sorted and unique")
    return names


def parse_member(args: tuple[str, str]) -> dict:
    zip_path, member = args
    with zipfile.ZipFile(zip_path) as zf:
        info = zf.getinfo(member)
        with zf.open(info) as raw:
            res = endf_tsl.read_mt4_first_temperature(endf_tsl.iter_text_lines(raw))
        res["member"] = member
        res["member_crc32"] = f"{info.CRC:08x}"
        res["member_size"] = info.file_size
    if not res.get("has_mt4"):
        return res
    values = res.pop("values")
    arr = array.array("d", values)
    if sys.byteorder != "little":
        arr.byteswap()
    payload = arr.tobytes()
    res["payload"] = payload
    res["sha256"] = hashlib.sha256(payload).hexdigest()
    res["value_count"] = len(values)
    res["zero_count"] = sum(1 for v in values if v == 0.0)
    res["negative_count"] = sum(1 for v in values if v < 0.0)
    res["distinct_count"] = len(set(payload[i:i + 8] for i in range(0, len(payload), 8)))
    res["min"] = min(values)
    res["max"] = max(values)
    res.pop("b", None)
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--members", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    a = ap.parse_args()

    zip_path = Path(a.zip)
    data_root = Path(a.data_root).resolve()
    members = load_members(Path(a.members))
    with zipfile.ZipFile(zip_path) as zf:
        top = sorted(n for n in zf.namelist() if "/" not in n)
    if top != members:
        missing = sorted(set(members) - set(top))
        extra = sorted(set(top) - set(members))
        raise SystemExit(f"top-level members differ from pinned list: missing={missing} extra={extra}")

    series_dir = Path(a.samples_dir) / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for old in series_dir.glob("*"):
        old.unlink()
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    excluded: list[dict] = []
    seen: dict[str, str] = {}
    total_values = total_zero = total_neg = 0
    with concurrent.futures.ProcessPoolExecutor(a.jobs) as pool:
        for res in pool.map(parse_member, [(str(zip_path), m) for m in members]):
            m = res["member"]
            if not res.get("has_mt4"):
                excluded.append({"member": m, "reason": "no_mf7_mt4"})
                print(f"exclude {m}: no MF7/MT4", flush=True)
                continue
            meta = {k: res[k] for k in ("mat", "za", "awr", "lat", "lasym", "lln", "temperature_k", "n_beta", "n_alpha", "lt")}
            if res["lln"] != 0:
                excluded.append({"member": m, "reason": "lln_1_stores_ln_S", **meta})
                print(f"exclude {m}: LLN={res['lln']} (ln S)", flush=True)
                continue
            if res["lasym"] != 0:
                excluded.append({"member": m, "reason": "lasym_nonzero_asymmetric_table", **meta})
                print(f"exclude {m}: LASYM={res['lasym']}", flush=True)
                continue
            if res["sha256"] in seen:
                excluded.append({"member": m, "reason": "duplicate_table", "duplicate_of": seen[res["sha256"]], **meta})
                print(f"exclude {m}: identical S table to {seen[res['sha256']]}", flush=True)
                continue
            if res["value_count"] < 1000 or res["distinct_count"] < 100:
                raise SystemExit(f"{m}: degenerate table value_count={res['value_count']} distinct={res['distinct_count']}")
            seen[res["sha256"]] = m
            payload = res.pop("payload")
            out = series_dir / (m[: -len(".jeff")] + ".f64")
            out.write_bytes(payload)
            stored = array.array("d")
            stored.frombytes(payload)
            if sys.byteorder != "little":
                stored.byteswap()
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.resolve().relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": res["value_count"],
                "source_member": m,
                "member_crc32": res["member_crc32"],
                "member_size": res["member_size"],
                **meta,
                "other_temperatures_k": res["other_temperatures_k"],
                "alpha_strictly_ascending": res["alpha_strictly_ascending"],
                "beta_strictly_ascending": res["beta_strictly_ascending"],
                "blank_fields": res["blank_fields"],
                "zero_count": res["zero_count"],
                "negative_count": res["negative_count"],
                "distinct_count": res["distinct_count"],
                "min": min(stored),
                "max": max(stored),
                "sha256": res["sha256"],
            }
            rows.append(row)
            total_values += res["value_count"]
            total_zero += res["zero_count"]
            total_neg += res["negative_count"]
            print(f"keep {m}: MAT={res['mat']} T0={res['temperature_k']}K NB={res['n_beta']} NA={res['n_alpha']} "
                  f"values={res['value_count']} zeros={res['zero_count']} min={row['min']:.6g} max={row['max']:.6g}", flush=True)

    with open(a.index, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in rows)
    agg = hashlib.sha256()
    for r in rows:
        agg.update(f"{r['source_member']} {r['sha256']}\n".encode())
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "zip": zip_path.name,
        "members_considered": len(members),
        "sample_count": len(rows),
        "total_values": total_values,
        "total_size_bytes": total_values * 8,
        "median_values": sizes[len(sizes) // 2] if sizes else 0,
        "zero_fraction": total_zero / total_values if total_values else None,
        "negative_count": total_neg,
        "excluded": excluded,
        "aggregate_sha256": agg.hexdigest(),
    }
    Path(a.stats).write_text(json.dumps(stats, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded"}, sort_keys=True))
    print(f"excluded={len(excluded)}")
    if not rows:
        raise SystemExit("no samples emitted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
