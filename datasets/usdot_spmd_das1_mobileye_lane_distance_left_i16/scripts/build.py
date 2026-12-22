"""Build LaneDistanceLeft int16 samples (one per Device x Trip) from the local
SPMD DataLane member. Usage: build.py DATA_ROOT"""
import array
import collections
import hashlib
import json
import os
import sys
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402
import spmdzip  # noqa: E402


class Trip:
    __slots__ = ("times", "codes", "crcs")

    def __init__(self):
        self.times = array.array("i")
        self.codes = array.array("h")
        self.crcs = array.array("I")


def group_rows(lines, stats):
    """Parse CSV lines and group (Time, code, row CRC32) by (Device, Trip)."""
    it = iter(lines)
    header = next(it)
    if header.startswith(b"\xef\xbb\xbf"):
        header = header[3:]
    if header.decode("ascii") != pins.CSV_HEADER:
        raise SystemExit(f"FATAL: unexpected CSV header {header[:200]!r}")
    trips = {}
    tol = pins.LATTICE_TOL
    scale = pins.SCALE
    rows = missing = outside = 0
    cmin, cmax = 1 << 30, -(1 << 30)
    for ln in it:
        if not ln:
            stats["blank_lines"] += 1
            continue
        f = ln.split(b",")
        if len(f) != pins.N_FIELDS:
            raise SystemExit(f"FATAL: {len(f)} fields in row {ln[:200]!r}")
        rows += 1
        key = (int(f[0]), int(f[1]))
        t = int(f[2])
        s = f[3]
        if not s:
            missing += 1
            continue
        x = float(s)
        k = round(x * scale)
        if abs(k / scale - x) >= tol:
            raise SystemExit(f"FATAL: off-lattice LaneDistanceLeft {s!r} in row {ln[:200]!r}")
        if k < cmin:
            cmin = k
        if k > cmax:
            cmax = k
        if k < pins.NOMINAL_MIN or k > pins.NOMINAL_MAX:
            outside += 1
        tr = trips.get(key)
        if tr is None:
            tr = trips[key] = Trip()
        tr.times.append(t)
        tr.codes.append(k)
        tr.crcs.append(zlib.crc32(ln))
    stats["rows"] = rows
    stats["rows_missing_left"] = missing
    stats["rows_outside_nominal_range"] = outside
    stats["code_min_all"] = cmin
    stats["code_max_all"] = cmax
    if cmin < pins.CODE_MIN or cmax > pins.CODE_MAX:
        raise SystemExit(f"FATAL: code range {cmin}..{cmax} outside {pins.CODE_MIN}..{pins.CODE_MAX}")
    return trips


def order_trip(tr):
    """Sort a trip by Time; drop exact duplicate rows. Returns (codes, times,
    exact_dups, conflicting_dups)."""
    n = len(tr.times)
    idx = sorted(range(n), key=lambda i: (tr.times[i], tr.crcs[i]))
    codes = array.array("h")
    times = array.array("i")
    exact = conflict = 0
    last_t = last_c = last_k = None
    for i in idx:
        t, c, k = tr.times[i], tr.crcs[i], tr.codes[i]
        if t == last_t:
            if c == last_c and k == last_k:
                exact += 1
                continue
            conflict += 1
            continue
        codes.append(k)
        times.append(t)
        last_t, last_c, last_k = t, c, k
    return codes, times, exact, conflict


def drop_reason(codes):
    n = len(codes)
    if n < pins.MIN_VALUES:
        return "short"
    cnt = collections.Counter(codes)
    if cnt.get(pins.HOLD_CODE, 0) * 100 >= pins.MAX_HOLD_PCT * n:
        return "hold"
    if cnt.most_common(1)[0][1] * 100 >= pins.MAX_MODE_PCT * n:
        return "mode"
    if len(cnt) < pins.MIN_DISTINCT:
        return "low_distinct"
    return None


def derive(lines):
    """Return (records, stats); records = sorted list of (device, trip, codes, info)."""
    stats = collections.Counter()
    trips = group_rows(lines, stats)
    stats["trips_total"] = len(trips)
    records = []
    steps = collections.Counter()
    for (dev, trip) in sorted(trips):
        codes, times, exact, conflict = order_trip(trips[(dev, trip)])
        stats["rows_exact_duplicate_dropped"] += exact
        if conflict:
            stats["trips_dropped_conflicting_duplicate_time"] += 1
            stats["rows_conflicting_duplicate_time"] += conflict
            continue
        why = drop_reason(codes)
        if why:
            stats[f"trips_dropped_{why}"] += 1
            stats[f"values_dropped_{why}"] += len(codes)
            continue
        d = [b - a for a, b in zip(times, times[1:])]
        steps.update(min(x, 11) if x != 10 else 10 for x in d)
        info = {
            "time_first_cs": times[0], "time_last_cs": times[-1],
            "time_gaps_over_10cs": sum(1 for x in d if x != 10),
            "hold_share": round(codes.count(pins.HOLD_CODE) / len(codes), 4),
        }
        records.append((dev, trip, codes, info))
        del trips[(dev, trip)]
    stats["kept_steps_eq_10cs"] = steps.get(10, 0)
    stats["kept_steps_ne_10cs"] = sum(v for k, v in steps.items() if k != 10)
    return records, dict(stats)


def sample_rel(dev, trip):
    return f"samples/{pins.DATASET_ID}/{pins.SERIES_ID}/dev{dev:05d}_trip{trip:05d}.bin"


def write_outputs(data_root, records, stats):
    sample_root = os.path.join(data_root, "samples", pins.DATASET_ID)
    series_dir = os.path.join(sample_root, pins.SERIES_ID)
    if os.path.isdir(sample_root):
        for dp, _dn, fn in os.walk(sample_root):
            for f in fn:
                if f.endswith(".bin"):
                    os.remove(os.path.join(dp, f))
    os.makedirs(series_dir, exist_ok=True)
    idx_dir = os.path.join(data_root, "index", pins.DATASET_ID)
    os.makedirs(idx_dir, exist_ok=True)
    rows = []
    for dev, trip, codes, info in records:
        rel = sample_rel(dev, trip)
        if sys.byteorder != "little":
            codes = array.array("h", codes)
            codes.byteswap()
        raw = codes.tobytes()
        with open(os.path.join(data_root, rel), "wb") as fh:
            fh.write(raw)
        rows.append({
            "dataset_id": pins.DATASET_ID, "series_id": pins.SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": len(codes),
            "min": min(codes), "max": max(codes), "sha256": hashlib.sha256(raw).hexdigest(),
            "device": dev, "trip": trip, **info,
        })
    rows.sort(key=lambda r: r["sample_path"])
    tmp = os.path.join(idx_dir, "samples.jsonl.part")
    with open(tmp, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    stats = dict(stats)
    stats["samples"] = len(rows)
    stats["values"] = sum(r["value_count"] for r in rows)
    stats["bytes"] = sum(r["sample_size_bytes"] for r in rows)
    vc = sorted(r["value_count"] for r in rows)
    stats["median_values"] = vc[len(vc) // 2] if vc else 0
    stats["min_values"] = vc[0] if vc else 0
    stats["max_values"] = vc[-1] if vc else 0
    stats["devices"] = len({r["device"] for r in rows})
    allc = collections.Counter()
    for _d, _t, codes, _i in records:
        allc.update(codes)
    tot = sum(allc.values()) or 1
    stats["hold_share_kept"] = round(allc.get(pins.HOLD_CODE, 0) / tot, 4)
    stats["distinct_codes_kept"] = len(allc)
    fdir = os.path.join(data_root, "filtered", pins.DATASET_ID)
    os.makedirs(fdir, exist_ok=True)
    with open(os.path.join(fdir, "build_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    return stats


def main():
    data_root = sys.argv[1]
    member = os.path.join(data_root, "downloads", pins.DATASET_ID, pins.LANE_FILE)
    if not os.path.isfile(member) or os.path.getsize(member) != pins.LANE_RANGE_BYTES:
        raise SystemExit(f"FATAL: missing or wrong-size {member}; run download.sh")
    t0 = time.time()
    records, stats = derive(spmdzip.iter_lines(member, spmdzip.real_spec()))
    print(f"parsed+grouped in {time.time() - t0:.0f}s", flush=True)
    stats = write_outputs(data_root, records, stats)
    print(json.dumps(stats, indent=1, sort_keys=True))
    if stats["samples"] < 20 or stats["median_values"] < pins.MIN_VALUES:
        raise SystemExit("FATAL: realized output below floor")


if __name__ == "__main__":
    main()
