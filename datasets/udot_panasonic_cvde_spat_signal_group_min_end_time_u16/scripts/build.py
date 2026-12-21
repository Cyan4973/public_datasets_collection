"""Build J2735 SPaT signal-group minEndTime samples (uint16 LE) from local shards.

Usage: build.py <DATA_ROOT>

Per intersection-day (21 records), the hourly .csv.gz shards are read in hour
order with csv + json. Each SPaT message's intersection_states array is
indexed by signalGroup (never by position); for every signal group 1..8 the
value is state-time-speed[0].timing.minEndTime, or 36001 (J2735 TimeMark
"unknown") when the timing object is absent. Then, per intersection-day:
degenerate groups (< 1000 values, mode share >= 0.80, < 64 distinct values)
are dropped, and in ascending group order a group equal to an already kept
group at >= 85 % of messages (coordinated twin phases; byte-identical is the
limit case) is dropped. Each kept group timeline is written as one sample.
"""
import array
import collections
import csv
import gzip
import hashlib
import json
import multiprocessing
import operator
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402

csv.field_size_limit(1 << 30)


class BuildError(Exception):
    pass


def decode_states(states_text):
    """intersection_states JSON text -> {signalGroup: (eventState, value, timing_present)}."""
    arr = json.loads(states_text)
    out = {}
    for e in arr:
        sg = e["signalGroup"]
        if sg in out:
            raise BuildError(f"duplicate signalGroup {sg}")
        sts = e["state-time-speed"]
        if len(sts) != 1:
            raise BuildError(f"signalGroup {sg}: {len(sts)} state-time-speed entries (expected exactly 1)")
        s0 = sts[0]
        state = s0.get("eventState", "")
        timing = s0.get("timing")
        if timing is None:
            out[sg] = (state, pins.UNAVAILABLE, False)
            continue
        if "minEndTime" not in timing:
            raise BuildError(f"signalGroup {sg}: timing without minEndTime")
        v = timing["minEndTime"]
        if not isinstance(v, int) or isinstance(v, bool) or not (0 <= v <= pins.TIMEMARK_MAX or v == pins.UNAVAILABLE):
            raise BuildError(f"signalGroup {sg}: minEndTime {v!r} outside 0..{pins.TIMEMARK_MAX} (or 36001)")
        out[sg] = (state, v, True)
    if set(out) != set(pins.SIGNAL_GROUPS):
        raise BuildError(f"signal groups {sorted(out)} != {list(pins.SIGNAL_GROUPS)}")
    return out


def iter_shard_rows(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header != pins.CSV_FIELDS:
            raise BuildError(f"{path}: header {header!r}")
        for row in reader:
            if len(row) != 3:
                raise BuildError(f"{path}: row with {len(row)} fields")
            yield row


def select_groups(series):
    """series: {g: array('H')} -> (kept list, dropped {g: reason}, eq {"a-b": frac})."""
    dropped = {}
    candidates = []
    for g in pins.SIGNAL_GROUPS:
        v = series[g]
        n = len(v)
        c = collections.Counter(v)
        mode_share = c.most_common(1)[0][1] / n if n else 1.0
        if n < pins.MIN_VALUES or mode_share >= pins.DEGEN_MODE_SHARE or len(c) < pins.DEGEN_MIN_DISTINCT:
            dropped[g] = f"degenerate (n={n}, mode_share={mode_share:.3f}, distinct={len(c)})"
        else:
            candidates.append(g)
    eq = {}
    for i, a in enumerate(pins.SIGNAL_GROUPS):
        for b in pins.SIGNAL_GROUPS[i + 1:]:
            eq[f"{a}-{b}"] = round(sum(map(operator.eq, series[a], series[b])) / len(series[a]), 4)
    kept = []
    for g in candidates:
        twin = None
        for k in kept:
            frac = sum(map(operator.eq, series[g], series[k])) / len(series[g])
            if frac >= pins.NEAR_DUP_EQ:
                twin = (k, frac)
                break
        if twin:
            dropped[g] = f"near-duplicate of signal group {twin[0]} (equal at {twin[1]:.4f} of messages)"
        else:
            kept.append(g)
    return kept, dropped, eq


def build_day(task):
    iid, day, shard_paths, want_rows = task
    series = {g: array.array("H") for g in pins.SIGNAL_GROUPS}
    states = {g: collections.Counter() for g in pins.SIGNAL_GROUPS}
    no_timing = {g: collections.Counter() for g in pins.SIGNAL_GROUPS}
    native_unknown = 0
    rows = 0
    prev = ""
    ts_ties = 0
    seen_ids = set()
    for path, n_hour in shard_paths:
        rows_hour = 0
        for ts, mid, st in iter_shard_rows(path):
            # Equal timestamps occur (distinct messages, distinct msg_id);
            # they are kept in the source $order and counted.
            if ts < prev:
                raise BuildError(f"{iid} {day}: tmstp_utc decreasing at {ts}")
            if ts == prev:
                ts_ties += 1
            prev = ts
            if mid in seen_ids:
                raise BuildError(f"{iid} {day}: duplicate msg_id {mid}")
            seen_ids.add(mid)
            if not ts.startswith(day):
                raise BuildError(f"{iid} {day}: tmstp_utc {ts} outside the day")
            try:
                dec = decode_states(st)
            except (BuildError, KeyError, TypeError, ValueError) as exc:
                raise BuildError(f"{iid} {day} {ts} msg {mid}: {exc}") from exc
            for g in pins.SIGNAL_GROUPS:
                state, v, has_timing = dec[g]
                series[g].append(v)
                states[g][state] += 1
                if not has_timing:
                    no_timing[g][state] += 1
                elif v == pins.UNAVAILABLE:
                    native_unknown += 1
            rows_hour += 1
        if rows_hour != n_hour:
            raise BuildError(f"{path}: {rows_hour} rows != pinned {n_hour}")
        rows += rows_hour
    if rows != want_rows:
        raise BuildError(f"{iid} {day}: {rows} rows != pinned {want_rows}")
    kept, dropped, eq = select_groups(series)
    samples = {}
    gstats = {}
    for g in pins.SIGNAL_GROUPS:
        v = series[g]
        c = collections.Counter(v)
        gstats[str(g)] = {
            "event_states": dict(sorted(states[g].items())),
            "timing_absent_by_state": dict(sorted(no_timing[g].items())),
            "unavailable_36001": c.get(pins.UNAVAILABLE, 0),
            "distinct": len(c),
            "mode_share": round(c.most_common(1)[0][1] / len(v), 4),
            "kept": g in kept,
        }
    for g in kept:
        samples[g] = series[g].tobytes() if sys.byteorder == "little" else _swap(series[g])
    return {
        "intersection_id": iid, "date_utc": day, "rows": rows, "tmstp_ties": ts_ties, "kept": kept,
        "dropped": {str(k): r for k, r in sorted(dropped.items())},
        "native_36001_with_timing": native_unknown,
        "pair_equal_fraction": eq, "groups": gstats, "samples": samples,
    }


def _swap(a):
    b = array.array("H", a)
    b.byteswap()
    return b.tobytes()


def main():
    data_root = sys.argv[1]
    dl = os.path.join(data_root, "downloads", pins.DATASET_ID)
    out_dir = os.path.join(data_root, "samples", pins.DATASET_ID, pins.SERIES_ID)
    idx_dir = os.path.join(data_root, "index", pins.DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", pins.DATASET_ID)
    tasks = []
    for (iid, day), counts in sorted(pins.HOURLY_COUNTS.items()):
        paths = []
        for hour, n in enumerate(counts):
            p = os.path.join(dl, pins.shard_name(iid, day, hour))
            if not os.path.isfile(p):
                raise SystemExit(f"missing local shard {p}; run download.sh first")
            paths.append((p, n))
        tasks.append((iid, day, paths, sum(counts)))
    procs = min(len(tasks), max(1, (os.cpu_count() or 2) - 1), 21)
    with multiprocessing.Pool(procs) as pool:
        results = pool.map(build_day, tasks, chunksize=1)

    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(flt_dir, exist_ok=True)
    index = []
    stats_days = []
    for res in results:
        for g, blob in sorted(res.pop("samples").items()):
            name = f"i{res['intersection_id']}_{res['date_utc']}_sg{g}.bin"
            rel = f"samples/{pins.DATASET_ID}/{pins.SERIES_ID}/{name}"
            with open(os.path.join(data_root, rel), "wb") as f:
                f.write(blob)
            vals = array.array("H")
            vals.frombytes(blob)
            if sys.byteorder != "little":
                vals.byteswap()
            index.append({
                "dataset_id": pins.DATASET_ID, "series_id": pins.SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(blob), "value_count": len(vals),
                "intersection_id": res["intersection_id"], "date_utc": res["date_utc"], "signal_group": g,
                "min": min(vals), "max": max(vals),
                "unavailable_36001_count": vals.count(pins.UNAVAILABLE),
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
        stats_days.append(res)
    index.sort(key=lambda r: r["sample_path"])
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for r in index:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    dropped_n = sum(len(d["dropped"]) for d in stats_days)
    summary = {
        "dataset_id": pins.DATASET_ID, "intersection_days": len(stats_days),
        "source_rows": sum(d["rows"] for d in stats_days),
        "samples": len(index), "total_values": total_values, "total_bytes": total_bytes,
        "group_samples_dropped": dropped_n,
        "unavailable_36001_values": sum(r["unavailable_36001_count"] for r in index),
        "days": stats_days,
    }
    with open(os.path.join(flt_dir, "build_stats.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    sizes = sorted(r["value_count"] for r in index)
    print(f"samples={len(index)} values={total_values} bytes={total_bytes} "
          f"median_values={sizes[len(sizes) // 2] if sizes else 0} dropped_group_samples={dropped_n}")
    for d in stats_days:
        print(f"  {d['intersection_id']} {d['date_utc']} rows={d['rows']} kept={d['kept']} dropped={d['dropped']}")


if __name__ == "__main__":
    try:
        main()
    except BuildError as exc:
        raise SystemExit(f"BUILD FAIL: {exc}")
