"""Independent verification for nrel_dsgrid_tempo_ldv_l1l2_charging_load_f64.

Re-decodes every state's pinned footer and column chunks from the downloads
directory and re-derives each sample with code separate from tempo.build:
columns are decoded to label/INT96 objects (not codes), null rows are located
through itertools.compress, end_use is compared by label, the hour of each
time_est instant is recomputed in integer nanoseconds, and the output order is
obtained by sorting packed (county rank, household_and_vehicle_type rank,
hour, position) integers instead of direct placement; segment completeness
(every hour exactly once per end use) is checked on the sorted keys. Then it
compares sample bytes, every index field (including the lag-1 / lag-168
equality fractions, recomputed by byte comparison), degeneracy limits and the
manifest counts.
"""

import argparse
import hashlib
import itertools
import json
import math
import os
import struct
import sys
import tomllib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tempo  # noqa: E402  (constants, pinned-table loaders, footer checks)
import tempopq as pq  # noqa: E402


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def chunk_info(p, ptype):
    return {
        "type": ptype,
        "codec": p["codec"],
        "num_values": p["num_values"],
        "uncompressed": p["uncompressed"],
        "length": p["length"],
    }


def rederive(st, downloads, states, plan):
    foot = open(os.path.join(downloads, f"{st}.footer.bin"), "rb").read()
    meta, fcols = tempo.check_footer_meta(st, foot, states, plan)
    n = meta[3]
    labels = {}
    for c in ("end_use", "county", "household_and_vehicle_type"):
        p = plan[st][c]
        defs, vals = pq.decode_chunk(open(os.path.join(downloads, p["name"]), "rb").read(), chunk_info(p, 6), 1)
        if len(defs) != n or len(vals) != n:
            fail(f"{st}.{c}: nulls or wrong row count")
        labels[c] = vals
    # time_est decoded to INT96 objects (not codes); hour of each distinct
    # instant recomputed here from the Julian day / nanos-of-day fields.
    p = plan[st]["time_est"]
    tstats = {}
    tdefs, tvals = pq.decode_chunk(open(os.path.join(downloads, p["name"]), "rb").read(), chunk_info(p, 3), 1, tstats)
    if len(tdefs) != n or tstats.get("dictionary_size") != tempo.HOURS:
        fail(f"{st}.time_est: row count or dictionary size")
    hour_of = {}
    for b in set(tvals):
        nanos, jd = struct.unpack("<qi", b)
        sec_ns = (jd - 2440588) * 86400 * 10**9 + nanos
        h, r = divmod(sec_ns - tempo.T0_UTC * 10**9, 3600 * 10**9)
        if r or not 0 <= h < tempo.HOURS:
            fail(f"{st}: time_est instant off the EST-2012 hourly grid")
        hour_of[b] = h
    if sorted(hour_of.values()) != list(range(tempo.HOURS)):
        fail(f"{st}: time_est values are not exactly the 8,784-hour grid")
    if len(tstats["dictionary"]) != tempo.HOURS or set(tstats["dictionary"]) != set(hour_of):
        fail(f"{st}: time_est dictionary differs from the used instants")
    p = plan[st]["value"]
    vdefs, vals = pq.decode_chunk(open(os.path.join(downloads, p["name"]), "rb").read(), chunk_info(p, 5), 1)
    if len(vdefs) != n:
        fail(f"{st}.value: row count")
    if bytes(tdefs) != bytes(vdefs):
        fail(f"{st}: time_est nulls are not exactly the value nulls")
    if n - len(vals) != states[st]["value_null_count"]:
        fail(f"{st}: null count {n - len(vals)} != pinned {states[st]['value_null_count']}")
    for v in vals:
        if not (math.isfinite(v) and 0.0 <= v <= tempo.MAX_MWH):
            fail(f"{st}: value {v!r} outside [0, {tempo.MAX_MWH}]")
    smin = struct.unpack("<d", fcols["value"]["stat_min"])[0]
    smax = struct.unpack("<d", fcols["value"]["stat_max"])[0]
    if (min(vals), max(vals)) != (smin, smax):
        fail(f"{st}: value range differs from footer statistics")
    eu = labels["end_use"]
    if set(eu) != {tempo.L1L2, tempo.DCFC}:
        fail(f"{st}: end_use labels {set(eu)}")
    cty, hvt = labels["county"], labels["household_and_vehicle_type"]
    rank_c = {lab: i for i, lab in enumerate(sorted(set(cty)))}
    rank_h = {lab: i for i, lab in enumerate(sorted(set(hvt)))}
    if len(rank_h) >= 4096 or len(rank_c) >= 4096:
        fail(f"{st}: label ranks exceed the key layout")
    # Sort key per present row: (county rank, hvt rank, hour) packed above a
    # 24-bit position into the present L1/L2 values; sorting the packed ints
    # gives the permutation into (county, household_and_vehicle_type,
    # time_est) order.
    # time_est and value are both present exactly on the rows with vdefs == 1
    # (checked above), so their present-value lists align one to one.
    if len(tvals) != len(vals):
        fail(f"{st}: {len(tvals)} time_est values vs {len(vals)} values")
    present = itertools.compress(zip(eu, cty, hvt), vdefs)
    l1_vals = array("d")
    keys_l1 = []
    keys_dc = []
    for (e, c, h), t, v in zip(present, tvals, vals):
        k = ((rank_c[c] << 12 | rank_h[h]) << 14) | hour_of[t]
        if e == tempo.L1L2:
            keys_l1.append(k << 24 | len(l1_vals))
            l1_vals.append(v)
        else:
            keys_dc.append(k)
    if len(keys_l1) + len(keys_dc) != len(vals) or len(l1_vals) >= 1 << 24:
        fail(f"{st}: present rows and values misaligned")
    keys_l1.sort()
    keys_dc.sort()
    mask = (1 << 24) - 1
    sk_l1 = [k >> 24 for k in keys_l1]
    if sk_l1 != keys_dc:
        fail(f"{st}: L1/L2 and DCFC (segment, hour) key sets differ")
    H = tempo.HOURS
    if len(sk_l1) % H:
        fail(f"{st}: L1/L2 row count not a multiple of {H}")
    segs = []
    for j in range(0, len(sk_l1), H):
        seg = sk_l1[j] >> 14
        block = sk_l1[j : j + H]
        if block != [(seg << 14) | t for t in range(H)]:
            fail(f"{st}: a segment lacks some hour or repeats one")
        segs.append(seg)
    if len(set(segs)) != len(segs):
        fail(f"{st}: a segment has more than {H} rows")
    null_keys = {
        rank_c[c] << 12 | rank_h[h]
        for (c, h), d in zip(zip(cty, hvt), vdefs)
        if not d
    }
    if null_keys & set(segs):
        fail(f"{st}: null pad row inside a data segment")
    out = array("d", (l1_vals[k & mask] for k in keys_l1))
    return out, len(segs)


def lag_fraction(out, lag):
    """Share of within-segment pairs (t, t - lag) with equal doubles (by bits)."""
    H = tempo.HOURS
    raw = out.tobytes()
    eq = 0
    nseg = len(out) // H
    for s in range(nseg):
        b = raw[8 * s * H : 8 * (s + 1) * H]
        x = [b[i : i + 8] for i in range(0, len(b), 8)]
        eq += sum(map(bytes.__eq__, x[lag:], x[:-lag]))
    return round(eq / (nseg * (H - lag)), 6)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--states", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    states = tempo.load_states(args.states)
    plan = tempo.load_plan(args.plan)
    root = args.data_root
    ipath = os.path.join(root, "index", tempo.DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(ipath) if l.strip()]
    by_state = {r["state"]: r for r in rows}
    if len(rows) != len(states) or set(by_state) != set(states):
        fail(f"index states {sorted(by_state)} != pinned {sorted(states)}")
    sdir = os.path.join(root, "samples", tempo.DATASET_ID, tempo.SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir))
    if on_disk != sorted(f"state_{s}.bin" for s in states):
        fail(f"unexpected files in {sdir}: {on_disk}")
    total_vals = 0
    total_bytes = 0
    for st in states:
        try:
            out, nseg = rederive(st, args.downloads, states, plan)
        except pq.ParquetError as exc:
            fail(f"{st}: parquet decode error: {exc}")
        data = out.tobytes() if sys.byteorder == "little" else _swap(out)
        r = by_state[st]
        disk = open(os.path.join(root, r["sample_path"]), "rb").read()
        if disk != data:
            fail(f"{st}: sample bytes differ from re-derivation")
        zeros = sum(1 for v in out if v == 0.0)
        want = {
            "dataset_id": tempo.DATASET_ID,
            "series_id": tempo.SERIES_ID,
            "sample_path": f"samples/{tempo.DATASET_ID}/{tempo.SERIES_ID}/state_{st}.bin",
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": len(out),
            "state": st,
            "source_key": states[st]["key"],
            "source_etag": states[st]["etag"],
            "segments": nseg,
            "min": min(out),
            "max": max(out),
            "distinct_values": len(set(out)),
            "zero_fraction": round(zeros / len(out), 6),
            "lag1_equal_fraction": lag_fraction(out, 1),
            "lag168_equal_fraction": lag_fraction(out, tempo.LAG_WEEK),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        if r != want:
            diff = {k: (r.get(k), want.get(k)) for k in set(r) | set(want) if r.get(k) != want.get(k)}
            fail(f"{st}: index row differs: {diff}")
        if want["distinct_values"] < tempo.MIN_DISTINCT or want["max"] <= want["min"] or want["zero_fraction"] >= 0.95:
            fail(f"{st}: degenerate sample")
        if len(out) % tempo.HOURS:
            fail(f"{st}: value count not a multiple of {tempo.HOURS}")
        if want["lag168_equal_fraction"] < tempo.MIN_LAG168_EQUAL:
            fail(f"{st}: lag-168 equality {want['lag168_equal_fraction']} below {tempo.MIN_LAG168_EQUAL}")
        total_vals += len(out)
        total_bytes += len(data)
        print(
            f"verify_ok {st} values={len(out)} segments={nseg} zero={want['zero_fraction']} "
            f"distinct={want['distinct_values']} lag1_eq={want['lag1_equal_fraction']} "
            f"lag168_eq={want['lag168_equal_fraction']}",
            flush=True,
        )
    man = tomllib.load(open(args.manifest, "rb"))
    series = [s for s in man["series"] if s["id"] == tempo.SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if (s["sample_count"], s["total_size_bytes"], s.get("value_count")) != (len(states), total_bytes, total_vals):
        fail(
            f"manifest counts {(s['sample_count'], s['total_size_bytes'], s.get('value_count'))} "
            f"!= realized {(len(states), total_bytes, total_vals)}"
        )
    print(f"verify_done samples={len(states)} values={total_vals} bytes={total_bytes}")


def _swap(out):
    b = array("d", out)
    b.byteswap()
    return b.tobytes()


if __name__ == "__main__":
    main()
