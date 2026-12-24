#!/usr/bin/env python3
"""GoldenCheetah OpenData (HF Parquet mirror) per-second cycling power, uint16.

Subcommands (all read only local files):
  check-download <downloads dir> <log dir>
  build <data dir>
  verify <data dir>

See ../README.md for the selection, filters and conversion. `verify`
re-derives every sample with a separately written implementation (shared
only: the gcpq Parquet decoder and the pinned TSVs) and compares byte for byte.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import re
import statistics
import sys
import tomllib
from array import array
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gcpq  # noqa: E402

RECIPE = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(RECIPE))
DATASET_ID = "goldencheetah_hf_opendata_cycling_power_w_u16"
SERIES_ID = "gc_bike_power_w_u16"
CADENCE_SOURCES = os.path.join(REPO, "datasets", "goldencheetah_opendata_cycling_cadence_u8", "sources.tsv")

TS_IDS = ["athlete_id", "activity_id", "time_s"]
ACT_COLS = ["athlete_id", "activity_id", "start_time_utc", "utc_offset_minutes", "sport", "data_flags"]
ACT_DECODE = ["athlete_id", "activity_id", "start_time_utc", "sport", "data_flags"]

MIN_VALUES = 1000
MAX_ZERO_FRACTION = 0.90
MIN_DISTINCT = 10
PLATEAU_ROWS = 300
MIN_ONE_SECOND_STEPS = 0.95
SPORT = b"Bike"
FLAG_POWER = (3, ord("P"))
FLAG_GPS = (8, ord("G"))
U16_MAX = 65535


class RecipeError(RuntimeError):
    pass


# ------------------------------------------------------------ pinned TSVs ---


def read_tsv(path):
    with open(path, encoding="utf-8") as f:
        lines = [ln.rstrip("\n") for ln in f if ln.strip()]
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:]]


def pinned():
    footers = {(r["subdir"], r["part"]): r for r in read_tsv(os.path.join(RECIPE, "footers.tsv"))}
    sources = read_tsv(os.path.join(RECIPE, "sources.tsv"))
    return footers, sources


def excluded_athletes():
    out = set()
    with open(os.path.join(RECIPE, "excluded_athletes.txt"), encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                out.add(ln.encode())
    if len(out) != 460:
        raise RecipeError(f"excluded_athletes.txt holds {len(out)} ids, expected 460")
    return out


def footer_path(dl, sub, part):
    return os.path.join(dl, "footers", f"{sub}_{part}.tail")


def chunk_path(dl, r):
    return os.path.join(dl, "chunks", f"{r['subdir']}_{r['part']}_rg{int(r['row_group']):03d}_{r['kind']}.bin")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


_FOOTERS = {}


def load_meta(dl, footers, sub, part):
    key = (sub, part)
    if key not in _FOOTERS:
        fr = footers[key]
        path = footer_path(dl, sub, part)
        tail = open(path, "rb").read()
        if len(tail) != int(fr["footer_bytes"]) or hashlib.sha256(tail).hexdigest() != fr["footer_sha256"]:
            raise RecipeError(f"footer {path} does not match the pinned size / SHA-256")
        meta = gcpq.read_footer(tail)
        if len(meta[4]) != int(fr["num_row_groups"]):
            raise RecipeError(f"footer {path} row-group count mismatch")
        _FOOTERS[key] = meta
    return _FOOTERS[key]


def slice_columns(buf, base, cols, names):
    """Split a contiguous range buffer starting at file offset `base`."""
    out = {}
    for n in names:
        c = cols[n]
        a = c["start"] - base
        out[n] = buf[a : a + c["length"]]
    return out


def range_infos(meta, r):
    """Column infos covered by one pinned range, checked against the footer."""
    sub, kind, i = r["subdir"], r["kind"], int(r["row_group"])
    if sub == "timeseries":
        rgs = gcpq.row_groups(meta, TS_IDS + ["power_w"])
        names = TS_IDS if kind == "ids_time" else ["power_w"]
    else:
        rgs = gcpq.row_groups(meta, ACT_COLS)
        names = ACT_COLS
    rg = rgs[i]
    cols = rg["cols"]
    start = cols[names[0]]["start"]
    end = cols[names[-1]]["start"] + cols[names[-1]]["length"]
    pos = start
    for n in names:
        if cols[n]["start"] != pos:
            raise RecipeError(f"{sub} {r['part']} rg {i}: columns {names} are not contiguous")
        pos += cols[n]["length"]
    if start != int(r["offset"]) or end - start != int(r["length"]) or rg["num_rows"] != int(r["num_rows"]):
        raise RecipeError(f"{sub} {r['part']} rg {i} {kind}: pinned range disagrees with the footer")
    return rgs, cols, names, start


def decode_range(dl, footers, r, names_wanted):
    meta = load_meta(dl, footers, r["subdir"], r["part"])
    rgs, cols, names, base = range_infos(meta, r)
    buf = open(chunk_path(dl, r), "rb").read()
    if len(buf) != int(r["length"]):
        raise RecipeError(f"chunk {chunk_path(dl, r)} has {len(buf)} bytes, expected {r['length']}")
    parts = slice_columns(buf, base, cols, names)
    out = {}
    for n in names_wanted:
        defs, vals = gcpq.decode_chunk(parts[n], cols[n])
        out[n] = (defs, vals, cols[n])
    return out


# ---------------------------------------------------------- check-download --


def cmd_check_download(dl, log_dir):
    footers, sources = pinned()
    need = sorted({(r["subdir"], r["part"]) for r in sources})
    for sub, part in need:
        meta = load_meta(dl, footers, sub, part)
        cols = gcpq.schema_columns(meta)
        names = [c[0] for c in cols]
        want = TS_IDS + ["power_w"] if sub == "timeseries" else ACT_COLS
        if any(n not in names for n in want):
            raise RecipeError(f"{sub} {part}: schema lacks {want}")
    rows = []
    for r in sources:
        path = chunk_path(dl, r)
        size = os.path.getsize(path)
        if size != int(r["length"]):
            raise RecipeError(f"{path}: {size} bytes, expected {r['length']}")
        digest = sha256_file(path)
        if r["sha256"] != "-" and digest != r["sha256"]:
            raise RecipeError(f"{path}: SHA-256 {digest} != pinned {r['sha256']}")
        meta = load_meta(dl, footers, r["subdir"], r["part"])
        rgs, cols, names, base = range_infos(meta, r)
        buf = open(path, "rb").read()
        parts = slice_columns(buf, base, cols, names)
        for n in names:
            if n == "utc_offset_minutes":
                continue  # rides along in the contiguous range, never decoded
            defs, vals = gcpq.decode_chunk(parts[n], cols[n])
            if len(defs) != int(r["num_rows"]):
                raise RecipeError(f"{path} {n}: {len(defs)} rows, expected {r['num_rows']}")
            if n in ("athlete_id", "activity_id") and len(vals) != len(defs):
                raise RecipeError(f"{path} {n}: unexpected nulls in a key column")
        rows.append((r, digest))
    os.makedirs(log_dir, exist_ok=True)
    with open(os.path.join(log_dir, "chunk_sha256.tsv"), "w") as f:
        f.write("subdir\tpart\trow_group\tkind\tlength\tsha256\n")
        for r, d in rows:
            f.write(f"{r['subdir']}\t{r['part']}\t{r['row_group']}\t{r['kind']}\t{r['length']}\t{d}\n")
    print(f"check-download OK: {len(need)} footers, {len(rows)} column-chunk ranges decoded")


# ------------------------------------------------------ shared data loads ---


def load_activities(dl, footers, sources):
    """{(athlete_id, activity_id): (start_us or None, sport, flags)}"""
    acts = {}
    for r in sources:
        if r["subdir"] != "activities":
            continue
        meta = load_meta(dl, footers, r["subdir"], r["part"])
        el = {e[4].decode(): e for e in meta[2][1:] if 4 in e}
        lt = el["start_time_utc"].get(10, {}).get(8)
        if not lt or 2 not in lt.get(2, {}):
            raise RecipeError("activities.start_time_utc is not a microsecond TIMESTAMP")
        dec = decode_range(dl, footers, r, ACT_DECODE)
        cols = {n: gcpq.expand(dec[n][0], dec[n][1]) for n in ACT_DECODE}
        for a, b, t, s, f in zip(cols["athlete_id"], cols["activity_id"], cols["start_time_utc"], cols["sport"], cols["data_flags"]):
            if a is None or b is None:
                raise RecipeError("activities row without athlete_id / activity_id")
            key = (a, b)
            if key in acts:
                raise RecipeError(f"duplicate activities key {key}")
            acts[key] = (t, s, f)
    return acts


def ts_groups(sources):
    """{part: [[rg, rg+1, ...], ...]} maximal runs of consecutive selected row groups."""
    sel = defaultdict(set)
    for r in sources:
        if r["subdir"] == "timeseries":
            sel[r["part"]].add(int(r["row_group"]))
    out = {}
    for part in sorted(sel):
        rgs = sorted(sel[part])
        groups = []
        for g in rgs:
            if groups and groups[-1][-1] == g - 1:
                groups[-1].append(g)
            else:
                groups.append([g])
        out[part] = groups
    return out


def load_ts_rg(dl, footers, by_key, part, g):
    """Row-aligned lists athlete, activity, time, power for one row group."""
    ids = decode_range(dl, footers, by_key[(part, g, "ids_time")], TS_IDS)
    pw = decode_range(dl, footers, by_key[(part, g, "power")], ["power_w"])
    ath = ids["athlete_id"]
    act = ids["activity_id"]
    if len(ath[1]) != len(ath[0]) or len(act[1]) != len(act[0]):
        raise RecipeError(f"{part} rg {g}: null athlete_id / activity_id")
    time = gcpq.expand(ids["time_s"][0], ids["time_s"][1])
    defs, vals, info = pw["power_w"]
    power = gcpq.expand(defs, vals)
    return list(ath[1]), list(act[1]), time, power, info


def stats_athlete(rg_stats):
    a = rg_stats["cols"]["athlete_id"]
    b = rg_stats["cols"]["activity_id"]
    return a["min"], a["max"], b["min"], b["max"]


# ------------------------------------------------------------------- build --


def first_run_complete(rgs_stats, first_rg, ath, act):
    """Is the activity starting a group complete on its left side?"""
    if first_rg == 0:
        return True
    amin, amax, bmin, bmax = stats_athlete(rgs_stats[first_rg - 1])
    if amax != ath:
        return True  # sorted by athlete: the previous row group ends with another athlete
    return amin == ath and bmax < act


def last_run_complete(rgs_stats, last_rg, ath, act):
    if last_rg == len(rgs_stats) - 1:
        return True
    amin, amax, bmin, bmax = stats_athlete(rgs_stats[last_rg + 1])
    if amin != ath:
        return True
    return amax == ath and bmin > act


def classify(ath, act, time, power, acts, excluded):
    """Return (reason or None, info)."""
    if ath in excluded:
        return "cadence_recipe_athlete", None
    rec = acts.get((ath, act))
    if rec is None:
        return "unmatched_activity", None
    start, sport, flags = rec
    if start is None:
        return "no_start_time", None
    if sport != SPORT:
        return "not_bike", None
    if flags is None or len(flags) < 15 or flags[FLAG_POWER[0]] != FLAG_POWER[1]:
        return "no_power_flag", None
    if flags[FLAG_GPS[0]] != FLAG_GPS[1]:
        return "no_gps_flag", None
    ints = []
    for p in power:
        if p is None:
            return "null_power", None
        if math.isnan(p) or math.isinf(p):
            return "nonfinite_power", None
        if p < 0:
            return "negative_power", None
        if p != int(p):
            return "non_integer_power", None
        if p > U16_MAX:
            return "power_above_65535", None
        ints.append(int(p))
    for t in time:
        if t is None:
            return "null_time", None
        if not math.isfinite(t) or t != int(t):
            return "time_not_integer", None
    one = 0
    gaps = 0
    for a, b in zip(time, time[1:]):
        d = b - a
        if d < 1:
            return "time_not_strictly_increasing", None
        if d == 1:
            one += 1
        else:
            gaps += 1
    if len(time) > 1 and one < MIN_ONE_SECOND_STEPS * (len(time) - 1):
        return "time_step_not_1s", None
    n = len(ints)
    if n < MIN_VALUES:
        return "short_activity", None
    if ints.count(0) > MAX_ZERO_FRACTION * n:
        return "mostly_zero", None
    if len(set(ints)) < MIN_DISTINCT:
        return "low_distinct", None
    run = 1
    for a, b in zip(ints, ints[1:]):
        run = run + 1 if a == b else 1
        if run >= PLATEAU_ROWS and b != 0:
            return "constant_plateau", None
    return None, {"values": ints, "start": start, "time_last": int(time[-1]), "gaps": gaps}


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9._~-]", "_", s)


def derive_build(dl, log):
    footers, sources = pinned()
    excluded = excluded_athletes()
    acts = load_activities(dl, footers, sources)
    log(f"activities rows loaded: {len(acts)}")
    by_key = {(r["part"], int(r["row_group"]), r["kind"]): r for r in sources if r["subdir"] == "timeseries"}
    reasons = Counter()
    samples = []
    seen_payload = set()
    athletes_seen = set()
    for part, groups in ts_groups(sources).items():
        meta = load_meta(dl, footers, "timeseries", part)
        rgs_stats = gcpq.row_groups(meta, TS_IDS + ["power_w"])
        part_cands = defaultdict(list)
        for grp in groups:
            A, B, T, P = [], [], [], []
            rg_of_row = []
            for g in grp:
                a, b, t, p, _ = load_ts_rg(dl, footers, by_key, part, g)
                A += a
                B += b
                T += t
                P += p
                rg_of_row += [g] * len(a)
            for x, y in zip(A, A[1:]):
                if y < x:
                    raise RecipeError(f"{part} rows break athlete_id order")
            runs = []
            s = 0
            n = len(A)
            for i in range(1, n + 1):
                if i == n or A[i] != A[s] or B[i] != B[s]:
                    runs.append((s, i))
                    s = i
            keys = Counter((A[s], B[s]) for s, _ in runs)
            for k, (s, e) in enumerate(runs):
                ath, act = A[s], B[s]
                athletes_seen.add(ath)
                if keys[(ath, act)] > 1:
                    reasons["noncontiguous_activity"] += 1
                    continue
                if k == 0 and not first_run_complete(rgs_stats, grp[0], ath, act):
                    reasons["row_group_boundary"] += 1
                    continue
                if k == len(runs) - 1 and not last_run_complete(rgs_stats, grp[-1], ath, act):
                    reasons["row_group_boundary"] += 1
                    continue
                why, info = classify(ath, act, T[s:e], P[s:e], acts, excluded)
                if why:
                    reasons[why] += 1
                    continue
                info.update(athlete=ath, activity=act, part=part, rgs=sorted(set(rg_of_row[s:e])))
                part_cands[ath].append(info)
        for ath in sorted(part_cands):
            cands = sorted(part_cands[ath], key=lambda c: (c["start"], c["activity"]))
            latest_end = None
            kept = []
            for c in cands:
                if latest_end is not None and c["start"] < latest_end:
                    reasons["overlapping_recording"] += 1
                    continue
                end = c["start"] + c["time_last"] * 1_000_000
                latest_end = end if latest_end is None else max(latest_end, end)
                kept.append(c)
            for c in kept:
                payload = array("H", c["values"])
                if sys.byteorder != "little":
                    payload.byteswap()
                payload = payload.tobytes()
                h = hashlib.sha256(payload).hexdigest()
                if h in seen_payload:
                    reasons["duplicate_payload"] += 1
                    continue
                seen_payload.add(h)
                c["payload"] = payload
                c["sha256"] = h
                samples.append(c)
        log(f"{part}: {len(samples)} samples so far")
    return samples, reasons, athletes_seen


def index_row(c):
    ath = c["athlete"].decode()
    act = c["activity"].decode()
    rel = f"samples/{DATASET_ID}/{SERIES_ID}/{ath}__{safe_name(act)}.bin"
    vals = c["values"]
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel,
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": 2 * len(vals),
        "value_count": len(vals),
        "min": min(vals),
        "max": max(vals),
        "sha256": c["sha256"],
        "athlete_id": ath,
        "activity_id": act,
        "source_part": c["part"],
        "source_row_groups": c["rgs"],
        "start_time_utc_us": c["start"],
        "time_s_last": c["time_last"],
        "time_gap_count": c["gaps"],
    }


def cmd_build(data_dir):
    dl = os.path.join(data_dir, "downloads", DATASET_ID)
    out_dir = os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_dir, "index", DATASET_ID)
    filt_dir = os.path.join(data_dir, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    samples, reasons, athletes_seen = derive_build(dl, lambda m: print(m, flush=True))
    paths = set()
    rows = []
    per_athlete = Counter()
    for c in samples:
        row = index_row(c)
        if row["sample_path"] in paths:
            raise RecipeError(f"sample path collision {row['sample_path']}")
        paths.add(row["sample_path"])
        with open(os.path.join(data_dir, row["sample_path"]), "wb") as f:
            f.write(c["payload"])
        rows.append(row)
        per_athlete[row["athlete_id"]] += 1
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    vc = [r["value_count"] for r in rows]
    stats = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "values": sum(vc),
        "bytes": 2 * sum(vc),
        "median_values": statistics.median(vc) if vc else 0,
        "athletes_kept": len(per_athlete),
        "athletes_seen": len(athletes_seen),
        "parts_kept": len({r["source_part"] for r in rows}),
        "skip_reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1])),
        "samples_per_athlete_max": max(per_athlete.values()) if per_athlete else 0,
        "samples_per_athlete": dict(sorted(per_athlete.items())),
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in stats.items() if k != "samples_per_athlete"}, indent=1))


# ------------------------------------------------------------------ verify --
# Separate implementation: itertools.groupby runs, float.is_integer checks,
# a bisect-free overlap sweep and set-based plateau test.


def v_left_ok(stats, g, key):
    if g == 0:
        return True
    prev = stats[g - 1]["cols"]
    if prev["athlete_id"]["max"] < key[0]:
        return True
    if prev["athlete_id"]["min"] == prev["athlete_id"]["max"] == key[0]:
        return prev["activity_id"]["max"] < key[1]
    return False


def v_right_ok(stats, g, key):
    if g + 1 >= len(stats):
        return True
    nxt = stats[g + 1]["cols"]
    if nxt["athlete_id"]["min"] > key[0]:
        return True
    if nxt["athlete_id"]["min"] == nxt["athlete_id"]["max"] == key[0]:
        return nxt["activity_id"]["min"] > key[1]
    return False


def v_accept(rows, meta_row, excluded, key):
    """rows: list of (time, power). Returns (values, time_last, gaps) or None."""
    if key[0] in excluded or meta_row is None:
        return None
    start, sport, flags = meta_row
    if start is None or sport != b"Bike" or not flags or len(flags) < 15:
        return None
    if flags[3:4] != b"P" or flags[8:9] != b"G":
        return None
    pw = [p for _, p in rows]
    ts = [t for t, _ in rows]
    if None in pw or None in ts:
        return None
    if not all(math.isfinite(p) and p.is_integer() and 0 <= p <= 65535 for p in pw):
        return None
    if not all(math.isfinite(t) and t.is_integer() for t in ts):
        return None
    steps = [b - a for a, b in itertools.pairwise(ts)]
    if steps and (min(steps) < 1 or sum(1 for d in steps if d == 1) / len(steps) < 0.95):
        return None
    vals = [int(p) for p in pw]
    if len(vals) < 1000 or sum(1 for v in vals if v == 0) / len(vals) > 0.9 or len(set(vals)) < 10:
        return None
    if any(v != 0 and sum(1 for _ in grp) >= 300 for v, grp in itertools.groupby(vals)):
        return None
    return vals, int(ts[-1]), sum(1 for d in steps if d != 1)


def cmd_verify(data_dir):
    dl = os.path.join(data_dir, "downloads", DATASET_ID)
    footers, sources = pinned()
    excluded = excluded_athletes()
    # disjointness from the accepted cadence recipe, re-derived from its pins
    if os.path.exists(CADENCE_SOURCES):
        cad = {ln["filename"][:-4].encode() for ln in read_tsv(CADENCE_SOURCES)}
        if cad != excluded:
            raise RecipeError("excluded_athletes.txt differs from the cadence recipe's sources.tsv")
    acts = load_activities(dl, footers, sources)
    sel = defaultdict(list)
    for r in sources:
        if r["subdir"] == "timeseries" and r["kind"] == "power":
            sel[r["part"]].append(int(r["row_group"]))
    by_key = {(r["part"], int(r["row_group"]), r["kind"]): r for r in sources if r["subdir"] == "timeseries"}
    expected = []
    stats_checked = 0
    hashes = set()
    for part in sorted(sel):
        meta = load_meta(dl, footers, "timeseries", part)
        stats = gcpq.row_groups(meta, TS_IDS + ["power_w"])
        rgs = sorted(sel[part])
        # consecutive groups via groupby on (index - position)
        cands = defaultdict(list)
        for _, grp in itertools.groupby(enumerate(rgs), key=lambda t: t[1] - t[0]):
            grp = [g for _, g in grp]
            rows = []
            for g in grp:
                a, b, t, p, info = load_ts_rg(dl, footers, by_key, part, g)
                present = [x for x in p if x is not None]
                if present:
                    mx = max(present)
                    smax = info["max"]
                    if smax is not None and len(smax) == 4:
                        import struct as _s

                        if _s.unpack("<f", smax)[0] != mx:
                            raise RecipeError(f"{part} rg {g}: decoded power max {mx} != footer statistics")
                        stats_checked += 1
                rows.extend(zip(a, b, t, p))
            groups = [(k, [(t, p) for _, _, t, p in it]) for k, it in itertools.groupby(rows, key=lambda r: (r[0], r[1]))]
            counts = Counter(k for k, _ in groups)
            for pos, (key, rr) in enumerate(groups):
                if counts[key] != 1:
                    continue
                if pos == 0 and not v_left_ok(stats, grp[0], key):
                    continue
                if pos == len(groups) - 1 and not v_right_ok(stats, grp[-1], key):
                    continue
                res = v_accept(rr, acts.get(key), excluded, key)
                if res is None:
                    continue
                vals, tlast, gaps = res
                start = acts[key][0]
                cands[key[0]].append((start, key[1], vals, tlast, gaps))
        for ath in sorted(cands):
            frontier = -math.inf
            for start, act, vals, tlast, gaps in sorted(cands[ath], key=lambda c: (c[0], c[1])):
                if start < frontier:
                    continue
                frontier = max(frontier, start + tlast * 10**6)
                blob = b"".join(v.to_bytes(2, "little") for v in vals)
                h = hashlib.sha256(blob).hexdigest()
                if h in hashes:
                    continue
                hashes.add(h)
                expected.append((ath, act, blob, h, len(vals), min(vals), max(vals), tlast, gaps, start, part))
    # compare with the index and the sample files
    idx_path = os.path.join(data_dir, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(ln) for ln in open(idx_path, encoding="utf-8")]
    if len(index) != len(expected):
        raise RecipeError(f"index has {len(index)} rows, verify derived {len(expected)}")
    for row, (ath, act, blob, h, n, mn, mx, tlast, gaps, start, part) in zip(index, expected):
        exp_path = f"samples/{DATASET_ID}/{SERIES_ID}/{ath.decode()}__{re.sub(r'[^A-Za-z0-9._~-]', '_', act.decode())}.bin"
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": exp_path, "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(blob),
            "value_count": n, "min": mn, "max": mx, "sha256": h, "athlete_id": ath.decode(),
            "activity_id": act.decode(), "source_part": part, "start_time_utc_us": start,
            "time_s_last": tlast, "time_gap_count": gaps,
        }
        for k, v in want.items():
            if row.get(k) != v:
                raise RecipeError(f"index field {k} mismatch for {exp_path}: {row.get(k)!r} != {v!r}")
        with open(os.path.join(data_dir, exp_path), "rb") as f:
            if f.read() != blob:
                raise RecipeError(f"sample bytes differ: {exp_path}")
        if mn == mx:
            raise RecipeError(f"constant sample {exp_path}")
        if row["athlete_id"].encode() in excluded:
            raise RecipeError(f"sample from a cadence-recipe athlete: {exp_path}")
    on_disk = {f for f in os.listdir(os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)) if f.endswith(".bin")}
    if on_disk != {os.path.basename(r["sample_path"]) for r in index}:
        raise RecipeError("sample directory holds files not in the index (or misses some)")
    with open(os.path.join(RECIPE, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    total_bytes = sum(len(e[2]) for e in expected)
    total_vals = sum(e[4] for e in expected)
    if ser["sample_count"] != len(expected) or ser["total_size_bytes"] != total_bytes:
        raise RecipeError(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
                          f"!= realized {len(expected)}/{total_bytes}")
    med = statistics.median(e[4] for e in expected)
    if total_vals < 10_000 or med < 1000:
        raise RecipeError("acceptance floor not met")
    athletes = {e[0] for e in expected}
    print(f"verify OK: {len(expected)} samples, {total_vals} values, {total_bytes} bytes, median {med}, "
          f"{len(athletes)} athletes, {len({e[10] for e in expected})} part files, "
          f"{stats_checked} power chunks matched footer max statistics, 0 cadence-recipe athletes")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check-download")
    a.add_argument("downloads")
    a.add_argument("log_dir")
    b = sub.add_parser("build")
    b.add_argument("data_dir")
    c = sub.add_parser("verify")
    c.add_argument("data_dir")
    args = ap.parse_args()
    try:
        if args.cmd == "check-download":
            cmd_check_download(args.downloads, args.log_dir)
        elif args.cmd == "build":
            cmd_build(args.data_dir)
        else:
            cmd_verify(args.data_dir)
    except (RecipeError, gcpq.ParquetError, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
