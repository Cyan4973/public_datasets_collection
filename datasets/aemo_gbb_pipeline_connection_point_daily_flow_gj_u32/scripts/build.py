"""Build aemo_gbb_pipeline_connection_point_daily_flow_gj_u32 from the local bulk zips.

One sample per (ConnectionPointId, FlowDirection): the gas-day-ordered
ActualQuantity (exact integer GJ = TJ x 1000) of every Quality == OK day with
GasDate <= 2026-11-30, as little-endian uint32. Duplicate (point, direction,
gas day) rows (republished revisions, file overlap) resolve to the latest
LastUpdated (ties: the later bulk file). Absent and NIL days are skipped and
recorded, never filled. Samples whose kept values are all identical (e.g.
never-used points reporting 0.000 every day) are excluded and listed, then a
pinned greedy mirror-duplicate exclusion (see mirror_dedup) drops series that
repeat a physical flow already kept (interconnects reported by both adjoining
pipelines, one figure shared by several delivery streams).
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gbb_common import DATASET_ID, FILES, GAS_DATE_CUTOFF, GBBError, iter_rows  # noqa: E402

SERIES_ID = "connection_point_daily_flow_gj_u32"


def ordinal(gd: str) -> int:
    return dt.date(int(gd[0:4]), int(gd[5:7]), int(gd[8:10])).toordinal()


def iso(o: int) -> str:
    return dt.date.fromordinal(o).isoformat()


MIN_INFORMATIVE = 30


def mirror_dedup(survivors):
    """Greedy pinned mirror-duplicate exclusion.

    The GBB reports some physical flows more than once: at pipeline-to-pipeline
    interconnects both adjoining operators report the same metered quantity
    (one as DELIVERY, one as RECEIPT), and some offtakes share one figure across
    several delivery streams. Visit samples by (value_count desc, id asc,
    direction asc); candidate C is dropped as a duplicate of the first kept K
    (kept-list order) with
      (a) shared OK gas days            >= 0.90 * C.value_count,
      (b) informative shared days       >= 30   (C or K non-zero),
      (c) equal on informative days     >= 99 % of informative days.
    Integer arithmetic only. The span pre-filter (overlap of the date spans
    < 0.90 * C.value_count) and the mismatch early exit (100 * mismatches >
    min(nC, nK) >= informative days) cannot change the outcome.
    """
    items = []
    for key, _days, _dates, kept, _nil, _fids, values in survivors:
        ords = [ordinal(d) for d, _r in kept]
        o0 = ords[0]
        dense = [-1] * (ords[-1] - o0 + 1)
        for o, v in zip(ords, values):
            dense[o - o0] = v
        items.append({"key": key, "n": len(values), "o0": o0, "o1": ords[-1], "dense": dense,
                      "name": kept[-1][1][5]})
    items.sort(key=lambda it: (-it["n"], it["key"][0], it["key"][1]))
    kept_items, dropped = [], []
    stats = {"pairs_compared": 0, "pairs_prefiltered": 0}
    for c in items:
        match = None
        for k in kept_items:
            lo, hi = max(c["o0"], k["o0"]), min(c["o1"], k["o1"])
            if (hi - lo + 1) * 10 < 9 * c["n"]:
                stats["pairs_prefiltered"] += 1
                continue
            stats["pairs_compared"] += 1
            bound = min(c["n"], k["n"])
            cd, kd, co, ko = c["dense"], k["dense"], c["o0"], k["o0"]
            shared = inf = mism = 0
            ok = True
            for o in range(lo, hi + 1):
                a = cd[o - co]
                b = kd[o - ko]
                if a < 0 or b < 0:
                    continue
                shared += 1
                if a or b:
                    inf += 1
                    if a != b:
                        mism += 1
                        if 100 * mism > bound:
                            ok = False
                            break
            if not ok:
                continue
            eq = inf - mism
            if shared * 10 >= 9 * c["n"] and inf >= MIN_INFORMATIVE and eq * 100 >= 99 * inf:
                match = (k, shared, inf, eq)
                break
        if match is None:
            kept_items.append(c)
            continue
        k, shared, inf, eq = match
        dropped.append({
            "connection_point_id": c["key"][0], "flow_direction": c["key"][1],
            "connection_point_name": c["name"], "value_count": c["n"],
            "duplicate_of": {"connection_point_id": k["key"][0], "flow_direction": k["key"][1],
                             "connection_point_name": k["name"]},
            "shared_days": shared, "informative_days": inf, "equal_days": eq,
            "equal_fraction": round(eq / inf, 6),
        })
    dropped.sort(key=lambda d: (d["connection_point_id"], d["flow_direction"]))
    return dropped, stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)

    # key -> {gas_date: (last_updated, file_idx, quality, gj, facility_id, name, state)}
    rec: dict[tuple[int, str], dict[str, tuple]] = collections.defaultdict(dict)
    st = collections.Counter()
    for k in ("duplicate_rows_removed", "duplicate_rows_cross_file",
              "duplicate_rows_same_file", "duplicate_rows_value_differs",
              "rows_after_cutoff_dropped", "rows_ok", "rows_nil"):
        st[k] = 0  # report zero counts explicitly
    file_rows = {}
    for file_idx, (zname, member) in enumerate(FILES):
        path = os.path.join(dl, zname)
        if not os.path.isfile(path):
            raise SystemExit(f"missing {path}; run download.sh")
        n = 0
        for gd, cpid, direction, quality, gj, lu, fid, name, state in iter_rows(path, member):
            n += 1
            st[f"rows_{quality.lower()}"] += 1
            if gd > GAS_DATE_CUTOFF:
                st["rows_after_cutoff_dropped"] += 1
                continue
            key = (cpid, direction)
            new = (lu, file_idx, quality, gj, fid, name, state)
            old = rec[key].get(gd)
            if old is None:
                rec[key][gd] = new
                continue
            st["duplicate_rows_removed"] += 1
            st["duplicate_rows_cross_file" if old[1] != file_idx else "duplicate_rows_same_file"] += 1
            if (old[2], old[3]) != (quality, gj):
                st["duplicate_rows_value_differs"] += 1
            if (lu, file_idx) > (old[0], old[1]):
                rec[key][gd] = new
        file_rows[zname] = n
        print(f"read {zname}: {n} rows")

    all_days = set()
    for days in rec.values():
        all_days.update(days)
    if not all_days:
        raise SystemExit("no rows")
    g0, g1 = min(all_days), max(all_days)
    if g0 > "2018/10/01" or g1 != GAS_DATE_CUTOFF:
        raise SystemExit(f"gas-date coverage {g0}..{g1} does not reach 2018-10-01 .. {GAS_DATE_CUTOFF}")
    day_ords = {ordinal(d) for d in all_days}
    global_missing = [iso(o) for o in range(ordinal(g0), ordinal(g1) + 1) if o not in day_ords]

    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)

    index_rows, gap_rows, excluded = [], [], []
    multi_facility = []
    survivors = []  # (key, days, dates, kept, nil_days, fids, values) after the constant filter
    for key in sorted(rec):
        cpid, direction = key
        days = rec[key]
        dates = sorted(days)
        kept = [(d, days[d]) for d in dates if days[d][2] == "OK"]
        nil_days = len(dates) - len(kept)
        st["kept_nil_days"] += nil_days
        fids = sorted({r[4] for r in days.values()})
        if len(fids) > 1:
            multi_facility.append({"connection_point_id": cpid, "flow_direction": direction, "facility_ids": fids})
        values = [r[3] for _d, r in kept]
        if not values or len(set(values)) == 1:
            excluded.append({
                "connection_point_id": cpid, "flow_direction": direction,
                "ok_days": len(values), "nil_days": nil_days,
                "constant_value_gj": values[0] if values else None,
                "first_gas_date": dates[0].replace("/", "-"), "last_gas_date": dates[-1].replace("/", "-"),
                "connection_point_name": days[dates[-1]][5],
            })
            continue
        survivors.append((key, days, dates, kept, nil_days, fids, values))

    dropped, dedup_stats = mirror_dedup(survivors)
    st["mirror_dedup_pairs_compared"] = dedup_stats["pairs_compared"]
    st["mirror_dedup_pairs_prefiltered"] = dedup_stats["pairs_prefiltered"]
    dropped_keys = {(d["connection_point_id"], d["flow_direction"]) for d in dropped}

    for key, days, dates, kept, nil_days, fids, values in survivors:
        if key in dropped_keys:
            continue
        cpid, direction = key
        o0, o1 = ordinal(kept[0][0]), ordinal(kept[-1][0])
        kept_ords = [ordinal(d) for d, _r in kept]
        gaps = []
        for a, b in zip(kept_ords, kept_ords[1:]):
            if b - a > 1:
                gaps.append([iso(a + 1), iso(b - 1), b - a - 1])
        span = o1 - o0 + 1
        fname = f"{cpid}_{direction.lower()}.bin"
        data = struct.pack(f"<{len(values)}I", *values)
        with open(os.path.join(out_dir, fname), "wb") as fh:
            fh.write(data)
        last = days[dates[-1]]
        zeros = values.count(0)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{fname}",
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": len(values),
            "connection_point_id": cpid,
            "flow_direction": direction,
            "facility_ids": fids,
            "connection_point_name": last[5],
            "state": last[6],
            "first_gas_date": iso(o0),
            "last_gas_date": iso(o1),
            "span_days": span,
            "missing_days": span - len(values),
            "nil_days_in_span": sum(1 for d in dates if days[d][2] != "OK" and o0 <= ordinal(d) <= o1),
            "gap_runs": len(gaps),
            "min": min(values),
            "max": max(values),
            "distinct_values": len(set(values)),
            "zero_fraction": round(zeros / len(values), 6),
        })
        if gaps:
            gap_rows.append({"connection_point_id": cpid, "flow_direction": direction, "gaps": gaps})

    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "gaps.jsonl"), "w") as fh:
        for r in gap_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")

    counts = sorted(r["value_count"] for r in index_rows)
    m = len(counts)
    median = (counts[m // 2] if m % 2 else (counts[m // 2 - 1] + counts[m // 2]) / 2) if m else 0
    stats = {
        "dataset_id": DATASET_ID,
        "gas_date_cutoff": GAS_DATE_CUTOFF.replace("/", "-"),
        "file_rows": file_rows,
        "counters": dict(sorted(st.items())),
        "point_direction_keys": len(rec),
        "samples": m,
        "excluded_constant_or_empty": len(excluded),
        "excluded": excluded,
        "mirror_dedup_rule": {
            "visit_order": "value_count desc, connection_point_id asc, flow_direction asc",
            "min_shared_fraction_of_candidate": "0.90",
            "min_informative_days": MIN_INFORMATIVE,
            "min_equal_fraction_of_informative": "0.99",
            "informative_day": "shared OK gas day where candidate or kept value is non-zero",
        },
        "excluded_mirror_duplicates_count": len(dropped),
        "excluded_mirror_duplicates_values": sum(d["value_count"] for d in dropped),
        "excluded_mirror_duplicates": dropped,
        "keys_with_multiple_facility_ids": multi_facility,
        "global_first_gas_date": g0.replace("/", "-"),
        "global_last_gas_date": g1.replace("/", "-"),
        "global_missing_gas_days": global_missing,
        "total_values": sum(counts),
        "total_bytes": 4 * sum(counts),
        "median_values": median,
        "min_values": counts[0] if m else 0,
        "max_values": counts[-1] if m else 0,
        "samples_below_1000_values": sum(1 for c in counts if c < 1000),
        "total_missing_days_in_spans": sum(r["missing_days"] for r in index_rows),
        "global_max_gj": max((r["max"] for r in index_rows), default=0),
        "samples_max_above_65535": sum(1 for r in index_rows if r["max"] > 65535),
        "direction_samples": dict(collections.Counter(r["flow_direction"] for r in index_rows)),
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
        fh.write("\n")
    brief = {k: v for k, v in stats.items()
             if k not in ("excluded", "keys_with_multiple_facility_ids", "excluded_mirror_duplicates")}
    print(json.dumps(brief, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GBBError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
