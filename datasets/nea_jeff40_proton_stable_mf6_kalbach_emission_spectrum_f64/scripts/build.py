#!/usr/bin/env python3
"""Build JEFF-4.0 proton (stable targets) MF6/MT5 Kalbach-Mann float64 samples.

Streams the 288 pinned `p_ZZ-Sy-AAAg.jeff` members of
JEFF40-Evaluations-Proton-Stable.zip with zipfile (nothing is extracted),
walks MF6/MT5 with scripts/endf_mf6.py and writes, per retained member (one
proton + target evaluation), two little-endian IEEE-754 binary64 samples taken
from the same LAW=1 LANG=2 continuum tuples:

  * b0(E')  emission energy-spectrum density (1/eV)
  * r(E')   Kalbach-Mann precompound fraction (dimensionless, 0..1)

Selection (applied in sorted member order, identically re-derived by verify.py):
  no_mf6_mt5, below_1000_kalbach_tuples, degenerate_lt_100_distinct,
  dominant_fill_ge_80pct, duplicate_table (byte-identical b0 or r payload of an
  earlier kept member).
"""
from __future__ import annotations

import argparse
import array
import collections
import concurrent.futures
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import endf_mf6  # noqa: E402

DATASET_ID = "nea_jeff40_proton_stable_mf6_kalbach_emission_spectrum_f64"
SERIES = {
    "b0": "jeff40_proton_mf6_mt5_kalbach_b0_emission_spectrum_f64",
    "r": "jeff40_proton_mf6_mt5_kalbach_precompound_fraction_r_f64",
}
MIN_TUPLES = 1000
MIN_DISTINCT = 100
MAX_MODE_SHARE = 0.8


def load_members(path: Path) -> list[str]:
    names = [line.strip() for line in path.read_text(encoding="ascii").splitlines() if line.strip()]
    if names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit("expected member list must be sorted and unique")
    return names


def to_le_bytes(values: list[float]) -> bytes:
    arr = array.array("d", values)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def from_le_bytes(payload: bytes) -> array.array:
    arr = array.array("d")
    arr.frombytes(payload)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr


def series_stats(payload: bytes) -> dict:
    stored = from_le_bytes(payload)
    n = len(stored)
    words = [payload[i:i + 8] for i in range(0, len(payload), 8)]
    cnt = collections.Counter(words)
    mode_word, mode_n = cnt.most_common(1)[0] if n else (b"", 0)
    return {
        "value_count": n,
        "sample_size_bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "zero_count": sum(1 for v in stored if v == 0.0),
        "one_count": sum(1 for v in stored if v == 1.0),
        "distinct_count": len(cnt),
        "mode_value": from_le_bytes(mode_word)[0] if n else None,
        "mode_share": (mode_n / n) if n else None,
        "min": min(stored) if n else None,
        "max": max(stored) if n else None,
    }


def parse_member(args: tuple[str, str]) -> dict:
    zip_path, member = args
    with zipfile.ZipFile(zip_path) as zf:
        info = zf.getinfo(member)
        with zf.open(info) as raw:
            res = endf_mf6.read_mf6_mt5(endf_mf6.iter_text_lines(raw))
    res["member"] = member
    res["member_crc32"] = f"{info.CRC:08x}"
    res["member_size"] = info.file_size
    lab = res["header_text"][4] if len(res["header_text"]) > 4 else ""
    res["mf1_identification"] = " ".join(lab.split())
    desc = " ".join(res.pop("header_text"))
    res["mentions"] = [k for k in ("TENDL", "JENDL", "ENDF/B", "PADF") if k in desc]
    if not res.get("has_mf6_mt5"):
        return res
    res["payload"] = {"b0": to_le_bytes(res.pop("b0")), "r": to_le_bytes(res.pop("r"))}
    res["stats"] = {k: series_stats(v) for k, v in res["payload"].items()}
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
        names = sorted(zf.namelist())
    if names != members:
        raise SystemExit(f"zip members differ from pinned list: missing={sorted(set(members) - set(names))} "
                         f"extra={sorted(set(names) - set(members))}")

    series_dirs = {}
    for key, sid in SERIES.items():
        d = Path(a.samples_dir) / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*"):
            old.unlink()
        series_dirs[key] = d
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    excluded: list[dict] = []
    kept: list[dict] = []
    seen: dict[str, str] = {}
    totals = collections.Counter()
    zap_tuples = collections.Counter()
    with concurrent.futures.ProcessPoolExecutor(a.jobs) as pool:
        for res in pool.map(parse_member, [(str(zip_path), m) for m in members]):
            m = res["member"]
            if not res.get("has_mf6_mt5"):
                excluded.append({"member": m, "reason": "no_mf6_mt5"})
                print(f"exclude {m}: no MF6/MT5", flush=True)
                continue
            st = res["stats"]
            n = st["b0"]["value_count"]
            meta = {"mat": res["mat"], "za": res["za"], "awr": res["awr"], "lct": res["lct"], "nk": res["nk"],
                    "law_counts": res["law_counts"], "lang1_subsections": res["lang1_subsections"],
                    "lang2_subsections": res["lang2_subsections"], "discrete_skipped": res["discrete_skipped"],
                    "blank_fields": res["blank_fields"], "kalbach_tuples": n}
            reason = None
            if n < MIN_TUPLES:
                reason = "below_1000_kalbach_tuples"
            elif min(st[k]["distinct_count"] for k in SERIES) < MIN_DISTINCT:
                reason = "degenerate_lt_100_distinct"
            elif max(st[k]["mode_share"] for k in SERIES) >= MAX_MODE_SHARE:
                reason = "dominant_fill_ge_80pct"
            else:
                for k in SERIES:
                    h = st[k]["sha256"]
                    if h in seen:
                        reason = "duplicate_table"
                        meta["duplicate_of"] = seen[h]
                        break
            if reason:
                excluded.append({"member": m, "reason": reason, **meta})
                print(f"exclude {m}: {reason} tuples={n}", flush=True)
                continue
            for k in SERIES:
                seen[st[k]["sha256"]] = m
            for zap, _lip, _ne, ntup in res["lang2_subsections"]:
                zap_tuples[str(zap)] += ntup
            stem = m[: -len(".jeff")]
            for k, sid in SERIES.items():
                payload = res["payload"][k]
                out = series_dirs[k] / f"{stem}.f64"
                out.write_bytes(payload)
                s = st[k]
                row = {
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": str(out.resolve().relative_to(data_root)),
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "source_member": m,
                    "member_crc32": res["member_crc32"],
                    "member_size": res["member_size"],
                    "mf1_identification": res["mf1_identification"],
                    "description_mentions": res["mentions"],
                    **meta,
                    **s,
                }
                rows.append(row)
                totals[f"{k}_values"] += s["value_count"]
                totals[f"{k}_zero"] += s["zero_count"]
                totals[f"{k}_one"] += s["one_count"]
            kept.append({"member": m, "n": n, "b0": res["payload"]["b0"]})
            print(f"keep {m}: MAT={res['mat']} tuples={n} products={[z[0] for z in res['lang2_subsections']]} "
                  f"b0[min={st['b0']['min']:.6g} max={st['b0']['max']:.6g} mode_share={st['b0']['mode_share']:.3f}] "
                  f"r[ones={st['r']['one_count']} mode_share={st['r']['mode_share']:.3f}]", flush=True)

    # Informational same-shape screen: members with identical b0 length.
    by_len: dict[int, list[dict]] = collections.defaultdict(list)
    for k in kept:
        by_len[k["n"]].append(k)
    same_shape = []
    for n, grp in by_len.items():
        for i in range(len(grp)):
            for j in range(i + 1, len(grp)):
                x, y = grp[i]["b0"], grp[j]["b0"]
                eq = sum(1 for p in range(0, len(x), 8) if x[p:p + 8] == y[p:p + 8])
                same_shape.append({"a": grp[i]["member"], "b": grp[j]["member"], "values": n,
                                   "equal_fraction_b0": round(eq / n, 4)})
    same_shape.sort(key=lambda d: -d["equal_fraction_b0"])

    with open(a.index, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(k["n"] for k in kept)
    agg = hashlib.sha256()
    for r in rows:
        agg.update(f"{r['series_id']} {r['source_member']} {r['sha256']}\n".encode())
    nb0 = totals["b0_values"]
    stats = {
        "dataset_id": DATASET_ID,
        "series": SERIES,
        "zip": zip_path.name,
        "members_considered": len(members),
        "sample_count_per_series": len(kept),
        "values_per_series": nb0,
        "total_size_bytes_per_series": nb0 * 8,
        "total_size_bytes": 2 * nb0 * 8,
        "median_values": sizes[len(sizes) // 2] if sizes else 0,
        "b0_zero_fraction": totals["b0_zero"] / nb0 if nb0 else None,
        "r_zero_fraction": totals["r_zero"] / nb0 if nb0 else None,
        "r_one_fraction": totals["r_one"] / nb0 if nb0 else None,
        "tuples_by_product_zap": dict(sorted(zap_tuples.items(), key=lambda kv: int(kv[0]))),
        "excluded": excluded,
        "same_shape_pairs_top": same_shape[:50],
        "same_shape_pairs_count": len(same_shape),
        "aggregate_sha256": agg.hexdigest(),
    }
    Path(a.stats).write_text(json.dumps(stats, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("excluded", "same_shape_pairs_top")}, sort_keys=True))
    print(f"excluded={len(excluded)} reasons={dict(collections.Counter(e['reason'] for e in excluded))}")
    if same_shape:
        print(f"max same-shape b0 equal fraction={same_shape[0]}")
    if not kept:
        raise SystemExit("no samples emitted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
