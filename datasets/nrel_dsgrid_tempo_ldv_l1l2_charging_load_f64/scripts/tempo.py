"""Checks and build for nrel_dsgrid_tempo_ldv_l1l2_charging_load_f64.

Subcommands (all local-only except that download.sh feeds them curl output):

  check-listing  ListObjectsV2 XML of the reference/2024 prefix must list every
                 pinned state object with the pinned key, size and ETag.
  check-footer   a fetched footer must match its pinned length/sha256 and the
                 expected writer, schema, row group and column chunk layout
                 (states.tsv, chunks.tsv).
  check-chunk    a fetched column chunk must decode completely and satisfy the
                 per-column invariants (time_est: the 8,784-hour EST-2012 grid).
  build          decode every state's time_est / end_use /
                 household_and_vehicle_type / county / value chunks, keep the
                 non-null value rows whose end_use is electricity_ev_l1l2 and
                 write them as little-endian float64, one sample per state,
                 ordered by the table key (county, household_and_vehicle_type,
                 time_est): one 8,784-hour EST profile per segment, segments
                 in ascending (county label, household_and_vehicle_type label).
"""

import argparse
import collections
import hashlib
import json
import math
import os
import re
import sys
import time
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tempopq as pq  # noqa: E402

DATASET_ID = "nrel_dsgrid_tempo_ldv_l1l2_charging_load_f64"
SERIES_ID = "ev_l1l2_charging_energy_mwh_f64"
PREFIX = (
    "tempo/tempo-2022/v1.0.0/full_dataset/table.parquet/"
    "scenario=reference/tempo_project_model_years=2024/"
)
CREATED_BY = b"parquet-mr version 1.13.1 (build db4183109d5b734ec5930d870cdae161e408ddba)"
SPARK_VERSION = b"3.5.0"
SCHEMA = [
    ("time_est", 3, 1),
    ("end_use", 6, 1),
    ("household_and_vehicle_type", 6, 1),
    ("transportation", 6, 1),
    ("weather_2012", 6, 1),
    ("value", 5, 1),
    ("county", 6, 1),
]
L1L2 = b"electricity_ev_l1l2"
DCFC = b"electricity_ev_dcfc"
HOURS = 8784
# 2012-01-01 00:00 EST == 2012-01-01 05:00 UTC; hourly, period-beginning.
T0_UTC = 1325394000
DATA_COLUMNS = ["time_est", "end_use", "household_and_vehicle_type", "county", "value"]
LAG_WEEK = 168
MIN_LAG168_EQUAL = 0.5  # below this the time mapping would be wrong
MIN_DISTINCT = 1000
MAX_MWH = 1000.0  # sanity bound for one county x segment x hour


def fail(msg):
    raise SystemExit(f"FATAL: {msg}")


def read_tsv(path):
    lines = [l.rstrip("\n").split("\t") for l in open(path) if l.strip()]
    head = lines[0]
    return [dict(zip(head, r)) for r in lines[1:]]


def load_states(path):
    rows = read_tsv(path)
    out = collections.OrderedDict()
    for r in rows:
        for k in ("size", "footer_bytes", "num_rows", "value_null_count"):
            r[k] = int(r[k])
        out[r["state"]] = r
    return out


def load_plan(path):
    out = collections.defaultdict(dict)
    for r in read_tsv(path):
        for k in ("offset", "length", "uncompressed", "num_values", "codec"):
            r[k] = int(r[k])
        out[r["state"]][r["column"]] = r
    return out


# ------------------------------------------------------------ listing ------


def check_listing(listing, states):
    x = open(listing, encoding="utf-8").read()
    if "<ListBucketResult" not in x:
        fail("listing is not a ListBucketResult")
    if re.search(r"<IsTruncated>true</IsTruncated>", x):
        fail("listing is truncated")
    items = re.findall(
        r"<Contents><Key>(.*?)</Key><LastModified>(.*?)</LastModified>"
        r"<ETag>(.*?)</ETag><Size>(\d+)</Size>",
        x,
    )
    listed = {}
    for key, _lm, etag, size in items:
        if not key.startswith(PREFIX):
            fail(f"listing key outside the pinned prefix: {key}")
        listed[key] = (int(size), etag.replace("&quot;", "").strip('"'))
    for st, r in states.items():
        if r["key"] not in listed:
            fail(f"{st}: pinned key not listed: {r['key']}")
        size, etag = listed[r["key"]]
        if size != r["size"] or etag != r["etag"]:
            fail(f"{st}: listed size/etag {size}/{etag} != pinned {r['size']}/{r['etag']}")
        m = re.search(r"/state=([A-Z]{2})/part-\d{5}-[0-9a-f-]+\.c000\.snappy\.parquet$", r["key"])
        if not m or m.group(1) != st:
            fail(f"{st}: unexpected key shape {r['key']}")
    per_state = collections.Counter(re.search(r"/state=([A-Z]{2})/", k).group(1) for k in listed)
    for st in states:
        if per_state[st] != 1:
            fail(f"{st}: partition has {per_state[st]} files, expected exactly 1")
    print(f"listing_ok objects={len(listed)} pinned_states={len(states)}")


# ------------------------------------------------------------- footer ------


def check_footer_meta(st, foot, states, plan):
    r = states[st]
    if len(foot) != r["footer_bytes"]:
        fail(f"{st}: footer length {len(foot)} != pinned {r['footer_bytes']}")
    if hashlib.sha256(foot).hexdigest() != r["footer_sha256"]:
        fail(f"{st}: footer sha256 mismatch")
    meta = pq.read_footer(foot)
    if meta.get(6) != CREATED_BY:
        fail(f"{st}: created_by {meta.get(6)!r}")
    kv = {e[1]: e.get(2) for e in meta.get(5, [])}
    if kv.get(b"org.apache.spark.version") != SPARK_VERSION:
        fail(f"{st}: spark version {kv.get(b'org.apache.spark.version')!r}")
    if pq.schema_leaves(meta) != SCHEMA:
        fail(f"{st}: schema {pq.schema_leaves(meta)}")
    if meta[3] != r["num_rows"]:
        fail(f"{st}: num_rows {meta[3]} != pinned {r['num_rows']}")
    if len(meta[4]) != 1:
        fail(f"{st}: {len(meta[4])} row groups, expected 1")
    nr, cols = pq.column_chunks(meta, DATA_COLUMNS)[0]
    if nr != r["num_rows"]:
        fail(f"{st}: row group rows {nr}")
    for c in DATA_COLUMNS:
        p = plan[st][c]
        i = cols[c]
        got = (i["start"], i["length"], i["uncompressed"], i["num_values"], i["codec"])
        want = (p["offset"], p["length"], p["uncompressed"], p["num_values"], p["codec"])
        if got != want:
            fail(f"{st}.{c}: footer chunk {got} != plan {want}")
        if i["num_values"] != nr or i["codec"] != 1:
            fail(f"{st}.{c}: num_values/codec")
    for c in ("end_use", "household_and_vehicle_type", "county"):
        if cols[c]["null_count"] != 0:
            fail(f"{st}.{c}: null_count {cols[c]['null_count']}")
    if cols["end_use"]["stat_min"] != DCFC or cols["end_use"]["stat_max"] != L1L2:
        fail(f"{st}: end_use statistics {cols['end_use']['stat_min']!r}..{cols['end_use']['stat_max']!r}")
    vn = cols["value"]["null_count"]
    if vn != r["value_null_count"] or cols["time_est"]["null_count"] != vn:
        fail(f"{st}: value/time_est null counts {vn}/{cols['time_est']['null_count']} != pinned {r['value_null_count']}")
    return meta, cols


# -------------------------------------------------------------- chunks -----


COL_TYPES = {"time_est": pq.INT96, "value": pq.DOUBLE}


def time_code_hours(st, labels, dict_size):
    """Map time_est dictionary codes to hour indices 0..HOURS-1.

    The chunk's dictionary page must hold exactly the 8,784 hourly instants
    2012-01-01T05:00Z (00:00 EST) onward and no other label may appear.
    """
    if dict_size != HOURS or len(labels) != HOURS:
        fail(f"{st}: time_est dictionary has {dict_size} entries / {len(labels)} labels, expected {HOURS}")
    hours = array("H")
    for b in labels:
        sec = pq.int96_to_unix_seconds(b)
        k, r = divmod(sec - T0_UTC, 3600)
        if r or not 0 <= k < HOURS:
            fail(f"{st}: time_est {sec} is not on the EST-2012 hourly grid")
        hours.append(int(k))
    if sorted(hours) != list(range(HOURS)):
        fail(f"{st}: time_est dictionary is not the 8,784-hour EST-2012 grid")
    return hours


def decode_column(st, col, buf, plan, stats=None):
    p = plan[st][col]
    if len(buf) != p["length"]:
        fail(f"{st}.{col}: chunk length {len(buf)} != plan {p['length']}")
    info = {
        "type": COL_TYPES.get(col, pq.BYTE_ARRAY),
        "codec": p["codec"],
        "num_values": p["num_values"],
        "uncompressed": p["uncompressed"],
        "length": p["length"],
    }
    if col == "value":
        return pq.decode_chunk(buf, info, 1, stats)
    if col == "time_est":
        st2 = {} if stats is None else stats
        defs, codes, labels = pq.decode_chunk(buf, info, 1, st2, as_codes=True)
        st2.pop("dictionary", None)
        return defs, codes, time_code_hours(st, labels, st2.get("dictionary_size"))
    defs, codes, labels = pq.decode_chunk(buf, info, 1, stats, as_codes=True)
    if defs.count(0):
        fail(f"{st}.{col}: {defs.count(0)} nulls")
    return codes, labels


def check_values(st, vals):
    bad = 0
    neg = 0
    for v in vals:
        if not math.isfinite(v) or v > MAX_MWH:
            bad += 1
        elif v < 0:
            neg += 1
    if bad or neg:
        fail(f"{st}: {bad} non-finite/out-of-range and {neg} negative values")


def check_chunk(path, st, col, plan):
    buf = open(path, "rb").read()
    stats = {}
    out = decode_column(st, col, buf, plan, stats)
    stats.pop("dictionary", None)
    if col == "time_est":
        defs, codes, _hours = out
        if len(codes) != len(defs) - defs.count(0):
            fail(f"{st}.time_est: code count != present rows")
        print(f"chunk_ok {st}.time_est rows={len(defs)} nulls={defs.count(0)} grid=8784h pages={stats}")
    elif col == "value":
        defs, vals = out
        check_values(st, vals)
        print(f"chunk_ok {st}.value rows={len(defs)} present={len(vals)} pages={stats}")
    else:
        codes, labels = out
        if col == "end_use" and sorted(labels) != sorted([L1L2, DCFC]):
            fail(f"{st}: end_use labels {labels}")
        print(f"chunk_ok {st}.{col} rows={len(codes)} labels={len(labels)}")


# --------------------------------------------------------------- select ----


def select_l1l2(st, e_codes, e_labels, c_codes, c_labels, h_codes, h_labels, tdefs, t_codes, t_hours, vdefs, vals):
    """Keep present L1/L2 value rows and lay them out segment-major by hour.

    Segments (county, household_and_vehicle_type) are ranked by
    (county label bytes, household_and_vehicle_type label bytes); the value of
    segment rank s at EST hour index t goes to out[s * HOURS + t].

    Returns (out array('d'), report dict). Fatal unless: the time_est and
    value definition levels agree row by row; every segment that has any
    non-null row has each of the HOURS hour indices exactly once for each end
    use; null rows belong only to segments without any data (dsgrid pad rows).
    """
    n = len(e_codes)
    if not (len(c_codes) == len(h_codes) == len(vdefs) == len(tdefs) == n):
        fail(f"{st}: column lengths differ")
    if tdefs != vdefs:
        bad = sum(1 for a, b in zip(tdefs, vdefs) if a != b)
        fail(f"{st}: time_est and value definition levels differ on {bad} rows")
    if len(t_codes) != len(vals):
        fail(f"{st}: {len(t_codes)} time_est codes vs {len(vals)} values")
    if sorted(e_labels) != sorted([L1L2, DCFC]):
        fail(f"{st}: end_use labels {e_labels}")
    if len(c_labels) >= 65536 or len(h_labels) >= 65536:
        fail(f"{st}: too many county / household_and_vehicle_type labels")
    l1 = e_labels.index(L1L2)
    l1_keys, l1_hours, l1_vals = array("I"), array("H"), array("d")
    dc_keys, dc_hours = array("I"), array("H")
    pad = set()
    vit = iter(vals)
    tit = iter(t_codes)
    nxt = vit.__next__
    tnxt = tit.__next__
    for e, c, h, d in zip(e_codes, c_codes, h_codes, vdefs):
        key = (c << 16) | h
        if d:
            v = nxt()
            t = t_hours[tnxt()]
            if e == l1:
                l1_keys.append(key)
                l1_hours.append(t)
                l1_vals.append(v)
            else:
                dc_keys.append(key)
                dc_hours.append(t)
        else:
            pad.add(key)
    if next(vit, None) is not None or next(tit, None) is not None:
        fail(f"{st}: more present values than definition levels")
    segs = set(l1_keys)
    if segs != set(dc_keys):
        fail(f"{st}: L1/L2 and DCFC segment sets differ")
    overlap = pad & segs
    if overlap:
        fail(f"{st}: {len(overlap)} segments mix null pad rows with data rows")
    order = sorted(segs, key=lambda k: (c_labels[k >> 16], h_labels[k & 0xFFFF]))
    rank = {k: i for i, k in enumerate(order)}
    nslot = len(order) * HOURS
    if len(l1_vals) != nslot or len(dc_keys) != nslot:
        fail(f"{st}: row counts L1/L2 {len(l1_vals)} DCFC {len(dc_keys)} != {HOURS} x {len(order)} segments")
    out = array("d", bytes(8 * nslot))
    seen = bytearray(nslot)
    for k, t, v in zip(l1_keys, l1_hours, l1_vals):
        i = rank[k] * HOURS + t
        if seen[i]:
            fail(f"{st}: duplicate L1/L2 hour {t} in a segment")
        seen[i] = 1
        out[i] = v
    seen_dc = bytearray(nslot)
    for k, t in zip(dc_keys, dc_hours):
        i = rank[k] * HOURS + t
        if seen_dc[i]:
            fail(f"{st}: duplicate DCFC hour {t} in a segment")
        seen_dc[i] = 1
    if seen.count(0) or seen_dc.count(0):
        fail(f"{st}: segments without every hour exactly once per end use")
    return out, {
        "segments": len(order),
        "pad_segments": len(pad),
        "null_rows": n - len(vals),
        "dcfc_rows": len(dc_keys),
    }


def lag_equal_fractions(out, lags=(1, LAG_WEEK)):
    """Fraction of values equal to the value `lag` hours earlier, same segment."""
    res = {}
    nseg = len(out) // HOURS
    for lag in lags:
        eq = eq_nz = pairs_nz = 0
        for s in range(nseg):
            seg = out[s * HOURS : (s + 1) * HOURS]
            for a, b in zip(seg[lag:], seg[:-lag]):
                if a == b:
                    eq += 1
                    if a != 0.0:
                        eq_nz += 1
                        pairs_nz += 1
                elif a != 0.0 or b != 0.0:
                    pairs_nz += 1
        pairs = nseg * (HOURS - lag)
        res[f"lag{lag}_equal_fraction"] = round(eq / pairs, 6)
        res[f"lag{lag}_equal_fraction_nonzero_pairs"] = round(eq_nz / pairs_nz, 6) if pairs_nz else None
    return res


def sample_stats(out):
    s = set(out)
    zeros = sum(1 for v in out if v == 0.0)
    return {
        "min": min(out),
        "max": max(out),
        "distinct_values": len(s),
        "zero_fraction": round(zeros / len(out), 6),
    }


def check_not_degenerate(st, stats):
    if stats["distinct_values"] < MIN_DISTINCT or stats["max"] <= stats["min"]:
        fail(f"{st}: degenerate sample {stats}")
    if stats["zero_fraction"] >= 0.95:
        fail(f"{st}: zero fraction {stats['zero_fraction']}")


def check_value_statistics(st, vals, vinfo):
    """Decoded min/max over all present values must equal the footer statistics."""
    import struct

    smin = struct.unpack("<d", vinfo["stat_min"])[0]
    smax = struct.unpack("<d", vinfo["stat_max"])[0]
    if min(vals) != smin or max(vals) != smax:
        fail(f"{st}: decoded value range {min(vals)}..{max(vals)} != footer statistics {smin}..{smax}")


def decode_state(st, downloads, states, plan):
    foot = open(os.path.join(downloads, f"{st}.footer.bin"), "rb").read()
    _meta, fcols = check_footer_meta(st, foot, states, plan)
    cols = {}
    for c in DATA_COLUMNS:
        buf = open(os.path.join(downloads, plan[st][c]["name"]), "rb").read()
        cols[c] = decode_column(st, c, buf, plan)
    vdefs, vals = cols["value"]
    if len(vdefs) - len(vals) != states[st]["value_null_count"]:
        fail(f"{st}: decoded nulls {len(vdefs) - len(vals)} != pinned")
    check_values(st, vals)
    check_value_statistics(st, vals, fcols["value"])
    e_codes, e_labels = cols["end_use"]
    tdefs, t_codes, t_hours = cols["time_est"]
    out, rep = select_l1l2(
        st, e_codes, e_labels, *cols["county"], *cols["household_and_vehicle_type"],
        tdefs, t_codes, t_hours, vdefs, vals,
    )
    rep["counties"] = len(cols["county"][1])
    rep["household_and_vehicle_types"] = len(cols["household_and_vehicle_type"][1])
    return out, rep


def build(args):
    states = load_states(args.states)
    plan = load_plan(args.plan)
    root = args.data_root
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(sdir):
        if f.endswith(".bin") or f.endswith(".tmp"):
            os.remove(os.path.join(sdir, f))
    rows = []
    ingest = {}
    total_vals = 0
    for st in states:
        t0 = time.time()
        out, rep = decode_state(st, args.downloads, states, plan)
        stats = sample_stats(out)
        check_not_degenerate(st, stats)
        lags = lag_equal_fractions(out)
        if lags[f"lag{LAG_WEEK}_equal_fraction"] < MIN_LAG168_EQUAL:
            fail(f"{st}: lag-{LAG_WEEK} equality {lags} below {MIN_LAG168_EQUAL}: wrong time mapping?")
        data = out.tobytes() if sys.byteorder == "little" else _swapped(out)
        name = f"state_{st}.bin"
        tmp = os.path.join(sdir, name + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, os.path.join(sdir, name))
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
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
            "segments": rep["segments"],
            "min": stats["min"],
            "max": stats["max"],
            "distinct_values": stats["distinct_values"],
            "zero_fraction": stats["zero_fraction"],
            "lag1_equal_fraction": lags["lag1_equal_fraction"],
            "lag168_equal_fraction": lags["lag168_equal_fraction"],
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        rows.append(row)
        ingest[st] = dict(rep, **stats, **lags, value_count=len(out))
        total_vals += len(out)
        print(
            f"[{st}] rows={states[st]['num_rows']} l1l2={len(out)} segments={rep['segments']} "
            f"pad_segments={rep['pad_segments']} zero={stats['zero_fraction']} "
            f"distinct={stats['distinct_values']} max={stats['max']} "
            f"lag1_eq={lags['lag1_equal_fraction']} lag168_eq={lags['lag168_equal_fraction']} "
            f"lag168_eq_nz={lags['lag168_equal_fraction_nonzero_pairs']} ({time.time() - t0:.1f}s)",
            flush=True,
        )
    with open(os.path.join(idir, "samples.jsonl.tmp"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(idir, "samples.jsonl.tmp"), os.path.join(idir, "samples.jsonl"))
    with open(os.path.join(fdir, "ingest_stats.json"), "w") as fh:
        json.dump(ingest, fh, indent=1, sort_keys=True)
    print(f"build_ok samples={len(rows)} values={total_vals} bytes={8 * total_vals}")


def _swapped(out):
    b = array("d", out)
    b.byteswap()
    return b.tobytes()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check-listing")
    a.add_argument("--listing", required=True)
    a.add_argument("--states", required=True)
    a = sub.add_parser("check-footer")
    a.add_argument("--state", required=True)
    a.add_argument("--footer", required=True)
    a.add_argument("--states", required=True)
    a.add_argument("--plan", required=True)
    a = sub.add_parser("check-chunk")
    a.add_argument("--state", required=True)
    a.add_argument("--column", required=True)
    a.add_argument("--file", required=True)
    a.add_argument("--plan", required=True)
    a = sub.add_parser("build")
    a.add_argument("--states", required=True)
    a.add_argument("--plan", required=True)
    a.add_argument("--downloads", required=True)
    a.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "check-listing":
            check_listing(args.listing, load_states(args.states))
        elif args.cmd == "check-footer":
            foot = open(args.footer, "rb").read()
            meta, _ = check_footer_meta(args.state, foot, load_states(args.states), load_plan(args.plan))
            print(f"footer_ok {args.state} rows={meta[3]}")
        elif args.cmd == "check-chunk":
            check_chunk(args.file, args.state, args.column, load_plan(args.plan))
        else:
            build(args)
    except pq.ParquetError as exc:
        fail(f"parquet decode error: {exc}")


if __name__ == "__main__":
    main()
