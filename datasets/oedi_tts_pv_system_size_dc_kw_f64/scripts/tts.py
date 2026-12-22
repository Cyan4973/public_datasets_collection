#!/usr/bin/env python3
"""LBNL Tracking the Sun 2024 pv_system_size_dc extractor (pure stdlib).

Subcommands
  pin <tail_file> <state> <key> <size> <etag>
        print one resources.tsv row from a footer tail fetched by discover.sh
  plan <resources.tsv> <download_dir> <state>
        print "name<TAB>start<TAB>end<TAB>length" for every pv_system_size_dc
        column chunk of that state file (from the pinned footer)
  check-state <resources.tsv> <download_dir> <state>
        decode the column of one state and validate it against the footer
  build <resources.tsv> <data_root> <dataset_id>
        write one little-endian float64 sample per state + index
  verify <resources.tsv> <data_root> <dataset_id> <manifest.toml>
        re-decode every sample from the downloaded chunks and check the output

Values are emitted bit-exactly as the stored Parquet DOUBLE (PLAIN
little-endian bytes, never re-encoded), in stored row order. Rows are dropped
only when the value is null (definition level 0; none exist in the pinned
release) or <= 0 (the Tracking the Sun missing-value code is -1; any other
non-positive value is dropped and counted separately). Non-finite values are
fatal.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import statistics
import struct
import sys
import tomllib
from array import array
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ttspq  # noqa: E402

COLUMN = "pv_system_size_dc"
SERIES = "pv_system_size_dc_kw_f64"
BASE_URL = "https://oedi-data-lake.s3.amazonaws.com/"
TSV_FIELDS = ("state", "key", "size", "etag", "footer_len", "footer_sha256", "num_rows",
              "num_row_groups", "chunk_bytes")
EXPECTED_STATES = 27
PRIMARY_CAP = 1_000_000_000


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def load_resources(path, expected=EXPECTED_STATES):
    rows = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(TSV_FIELDS):
                die(f"{path}: malformed row {line!r}")
            r = dict(zip(TSV_FIELDS, parts))
            for k in ("size", "footer_len", "num_rows", "num_row_groups", "chunk_bytes"):
                r[k] = int(r[k])
            if f"/state={r['state']}/" not in r["key"]:
                die(f"{path}: key {r['key']} does not belong to state {r['state']}")
            if r["state"] in rows:
                die(f"{path}: duplicate state {r['state']}")
            rows[r["state"]] = r
    if expected is not None and len(rows) != expected:
        die(f"{path}: {len(rows)} states, expected {expected}")
    return rows


def parse_footer_bytes(tail):
    meta, flen = ttspq.read_footer(tail)
    leaves = ttspq.schema_leaves(meta)
    rgs = ttspq.row_groups(meta)
    return meta, flen, leaves, rgs


def check_schema(state, meta, leaves, rgs):
    lf = leaves.get(COLUMN)
    if lf is None:
        raise ttspq.ParquetError(f"{state}: column {COLUMN} missing from schema")
    if lf["type"] != 5:
        raise ttspq.ParquetError(f"{state}: {COLUMN} physical type {lf['type']} is not DOUBLE (5)")
    if lf["max_rep"] != 0 or lf["max_def"] > 1:
        raise ttspq.ParquetError(f"{state}: {COLUMN} is not a flat REQUIRED/OPTIONAL column")
    if not rgs:
        raise ttspq.ParquetError(f"{state}: no row groups")
    for i, rg in enumerate(rgs):
        cc = rg["columns"].get(COLUMN)
        if cc is None:
            raise ttspq.ParquetError(f"{state}: row group {i} lacks {COLUMN}")
        if cc["type"] != 5 or cc["codec"] not in ttspq.CODEC_NAMES:
            raise ttspq.ParquetError(f"{state}: rg{i} type/codec {cc['type']}/{cc['codec']} unsupported")
        if cc["num_values"] != rg["num_rows"]:
            raise ttspq.ParquetError(f"{state}: rg{i} num_values {cc['num_values']} != rows {rg['num_rows']}")
    if sum(rg["num_rows"] for rg in rgs) != meta[3]:
        raise ttspq.ParquetError(f"{state}: row-group rows do not sum to file num_rows")


def load_state_footer(res, download_dir, state):
    r = res[state]
    path = os.path.join(download_dir, state, "footer.bin")
    with open(path, "rb") as fh:
        tail = fh.read()
    if len(tail) != r["footer_len"] + 8:
        die(f"{state}: footer.bin holds {len(tail)} bytes, pinned {r['footer_len'] + 8}")
    if hashlib.sha256(tail).hexdigest() != r["footer_sha256"]:
        die(f"{state}: footer.bin sha256 differs from the pinned value")
    meta, _flen, leaves, rgs = parse_footer_bytes(tail)
    check_schema(state, meta, leaves, rgs)
    if meta[3] != r["num_rows"] or len(rgs) != r["num_row_groups"]:
        die(f"{state}: footer rows/row groups {meta[3]}/{len(rgs)} != pinned {r['num_rows']}/{r['num_row_groups']}")
    tot = sum(rg["columns"][COLUMN]["compressed"] for rg in rgs)
    if tot != r["chunk_bytes"]:
        die(f"{state}: chunk bytes {tot} != pinned {r['chunk_bytes']}")
    return meta, leaves, rgs


def chunk_plan(rgs, size, footer_len):
    out = []
    data_end = size - footer_len - 8
    for i, rg in enumerate(rgs):
        cc = rg["columns"][COLUMN]
        start, ln = cc["chunk_start"], cc["compressed"]
        if start < 4 or start + ln > data_end:
            raise ttspq.ParquetError(f"rg{i} chunk [{start},{start + ln}) outside the data region")
        out.append((f"{COLUMN}.rg{i}.bin", start, start + ln - 1, ln, i))
    return out


def stat_double(st, fid):
    v = st.get(fid)
    if isinstance(v, bytes) and len(v) == 8:
        return struct.unpack("<d", v)[0]
    return None


def as_doubles(vals):
    a = array("d")
    a.frombytes(vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def decode_state_raw(res, download_dir, state, pagestats=None):
    """Return (present_value_bytes, null_count, stat_checks): every non-null stored double, file order."""
    r = res[state]
    _meta, leaves, rgs = load_state_footer(res, download_dir, state)
    plan = chunk_plan(rgs, r["size"], r["footer_len"])
    parts = []
    nulls = 0
    stat_checks = 0
    leaf = leaves[COLUMN]
    for name, _s, _e, ln, i in plan:
        with open(os.path.join(download_dir, state, name), "rb") as fh:
            buf = fh.read()
        if len(buf) != ln:
            die(f"{state}: {name} holds {len(buf)} bytes, expected {ln}")
        cc = rgs[i]["columns"][COLUMN]
        _reps, defs, vals = ttspq.read_column_chunk(buf, cc, leaf, pagestats)
        n_rows = rgs[i]["num_rows"]
        if len(defs) != n_rows:
            die(f"{state}: rg{i} decoded {len(defs)} level slots for {n_rows} rows")
        present = defs.count(leaf["max_def"]) if leaf["max_def"] else n_rows
        if len(vals) != present * 8:
            die(f"{state}: rg{i} value bytes {len(vals)} != 8 x {present}")
        nnull = n_rows - present
        st = cc["statistics"] or {}
        if 3 in st:
            if st[3] != nnull:
                die(f"{state}: rg{i} decoded {nnull} nulls, footer null_count {st[3]}")
            stat_checks += 1
        mn = stat_double(st, 6) if 6 in st else stat_double(st, 2)
        mx = stat_double(st, 5) if 5 in st else stat_double(st, 1)
        if present and (mn is not None or mx is not None):
            a = as_doubles(vals)
            if mn is not None and min(a) != mn:
                die(f"{state}: rg{i} decoded min {min(a)!r} != footer min {mn!r}")
            if mx is not None and max(a) != mx:
                die(f"{state}: rg{i} decoded max {max(a)!r} != footer max {mx!r}")
            stat_checks += 1
        parts.append(vals)
        nulls += nnull
    vals = b"".join(parts)
    a = as_doubles(vals)
    bad = sum(1 for v in a if not math.isfinite(v))
    if bad:
        die(f"{state}: {bad} non-finite values (policy: fatal)")
    if len(vals) // 8 + nulls != r["num_rows"]:
        die(f"{state}: present + null != footer num_rows")
    return vals, nulls, stat_checks


def filter_positive(vals):
    """Build-side filter: keep stored doubles > 0 (bit-exact), count the drops."""
    a = as_doubles(vals)
    keep = array("d", (v for v in a if v > 0.0))
    minus1 = sum(1 for v in a if v == -1.0)
    other = len(a) - len(keep) - minus1
    if sys.byteorder != "little":
        keep.byteswap()
    return keep.tobytes(), minus1, other


def decode_state(res, download_dir, state, pagestats=None):
    raw, nulls, stat_checks = decode_state_raw(res, download_dir, state, pagestats)
    kept, minus1, other = filter_positive(raw)
    return {"values": kept, "null_count": nulls, "sentinel_minus1_count": minus1,
            "other_nonpositive_count": other, "stat_checks": stat_checks,
            "present_count": len(raw) // 8}


def f32_exact_share(a):
    hits = 0
    for v in a:
        if struct.unpack("<f", struct.pack("<f", v))[0] == v:
            hits += 1
    return hits / len(a)


def sample_stats(vals):
    a = as_doubles(vals)
    cnt = Counter(vals[i:i + 8] for i in range(0, len(vals), 8))
    top_bits, top_n = cnt.most_common(1)[0]
    return {
        "min": min(a),
        "max": max(a),
        "distinct_values": len(cnt),
        "top_value": struct.unpack("<d", top_bits)[0],
        "top_value_share": round(top_n / len(a), 6),
        "f32_exact_share": round(f32_exact_share(a), 6),
        "above_1000_kw_count": sum(1 for v in a if v > 1000.0),
    }


# ------------------------------------------------------------------ commands --


def cmd_pin(tail_file, state, key, size, etag):
    with open(tail_file, "rb") as fh:
        tail = fh.read()
    size = int(size)
    meta, flen, leaves, rgs = parse_footer_bytes(tail)
    check_schema(state, meta, leaves, rgs)
    footer = tail[-flen:]
    chunk = sum(rg["columns"][COLUMN]["compressed"] for rg in rgs)
    chunk_plan(rgs, size, flen - 8)
    print("\t".join(str(x) for x in (state, key, size, etag, flen - 8, hashlib.sha256(footer).hexdigest(),
                                     meta[3], len(rgs), chunk)))


def cmd_plan(res_path, download_dir, state):
    res = load_resources(res_path)
    r = res[state]
    _meta, _leaves, rgs = load_state_footer(res, download_dir, state)
    for name, s, e, ln, _i in chunk_plan(rgs, r["size"], r["footer_len"]):
        print(f"{name}\t{s}\t{e}\t{ln}")


def cmd_check_state(res_path, download_dir, state):
    res = load_resources(res_path)
    pstats = {}
    out = decode_state(res, download_dir, state, pstats)
    kept = len(out["values"]) // 8
    if kept == 0:
        die(f"{state}: no positive values")
    pages = ",".join(f"{k}:{v}" for k, v in sorted(pstats.items()))
    print(f"check_state {state} ok rows={res[state]['num_rows']} kept={kept} nulls={out['null_count']} "
          f"minus1={out['sentinel_minus1_count']} other_nonpositive={out['other_nonpositive_count']} "
          f"stat_checks={out['stat_checks']} pages={pages}")


def index_row(dataset_id, res, state, out, rel):
    vals = out["values"]
    row = {
        "dataset_id": dataset_id,
        "series_id": SERIES,
        "sample_path": rel,
        "numeric_kind": "float",
        "bit_width": 64,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": len(vals),
        "value_count": len(vals) // 8,
        "source_url": BASE_URL + res[state]["key"],
        "source_etag": res[state]["etag"],
        "source_field": COLUMN,
        "state": state,
        "source_rows": res[state]["num_rows"],
        "null_count": out["null_count"],
        "sentinel_minus1_count": out["sentinel_minus1_count"],
        "other_nonpositive_count": out["other_nonpositive_count"],
        "sha256": hashlib.sha256(vals).hexdigest(),
    }
    row.update(sample_stats(vals))
    return row


def cmd_build(res_path, data_root, dataset_id):
    res = load_resources(res_path)
    download_dir = os.path.join(data_root, "downloads", dataset_id)
    sample_dir = os.path.join(data_root, "samples", dataset_id, SERIES)
    index_dir = os.path.join(data_root, "index", dataset_id)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(sample_dir, exist_ok=True)
    rows = []
    pstats = {}
    tot = Counter()
    for state in sorted(res):
        out = decode_state(res, download_dir, state, pstats)
        vals = out["values"]
        if not vals:
            die(f"{state}: no positive values")
        rel = f"samples/{dataset_id}/{SERIES}/state_{state}.f64"
        tmp = os.path.join(data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(vals)
        os.replace(tmp, os.path.join(data_root, rel))
        row = index_row(dataset_id, res, state, out, rel)
        rows.append(row)
        tot["rows"] += res[state]["num_rows"]
        tot["kept"] += row["value_count"]
        tot["bytes"] += len(vals)
        tot["nulls"] += out["null_count"]
        tot["minus1"] += out["sentinel_minus1_count"]
        tot["other"] += out["other_nonpositive_count"]
        print(f"sample {state} rows={res[state]['num_rows']} kept={row['value_count']} nulls={out['null_count']} "
              f"minus1={out['sentinel_minus1_count']} other_nonpositive={out['other_nonpositive_count']} "
              f"distinct={row['distinct_values']} min={row['min']!r} max={row['max']!r} "
              f"top={row['top_value']!r}@{row['top_value_share']} f32_exact={row['f32_exact_share']} "
              f">1MW={row['above_1000_kw_count']}")
    idx = os.path.join(index_dir, "samples.jsonl")
    with open(idx + ".tmp", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True, allow_nan=False) + "\n")
    os.replace(idx + ".tmp", idx)
    print("page_kinds " + ",".join(f"{k}:{v}" for k, v in sorted(pstats.items())))
    print(f"series {SERIES} samples={len(rows)} values={tot['kept']} bytes={tot['bytes']} source_rows={tot['rows']} "
          f"nulls={tot['nulls']} minus1={tot['minus1']} other_nonpositive={tot['other']} "
          f"median_values={statistics.median(r['value_count'] for r in rows)}")


def verify_filter(raw):
    """Independent verify-side filter over struct.iter_unpack (not the build's array path)."""
    kept = bytearray()
    minus1 = other = 0
    for (v,) in struct.iter_unpack("<d", raw):
        if v > 0.0:
            kept += struct.pack("<d", v)
        elif v == -1.0:
            minus1 += 1
        else:
            other += 1
    return bytes(kept), minus1, other


def cmd_verify(res_path, data_root, dataset_id, manifest_path):
    res = load_resources(res_path)
    download_dir = os.path.join(data_root, "downloads", dataset_id)
    with open(manifest_path, "rb") as fh:
        manifest = tomllib.load(fh)
    idx = os.path.join(data_root, "index", dataset_id, "samples.jsonl")
    with open(idx, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    by_state = {}
    for row in rows:
        if row.get("series_id") != SERIES:
            die(f"unexpected series {row.get('series_id')!r}")
        if row["state"] in by_state:
            die(f"duplicate index row {row['state']}")
        by_state[row["state"]] = row
    if set(by_state) != set(res):
        die(f"index states {sorted(set(by_state) ^ set(res))} differ from resources.tsv")
    d = os.path.join(data_root, "samples", dataset_id, SERIES)
    names = set(os.listdir(d))
    want = {f"state_{s}.f64" for s in res}
    if names != want:
        die(f"{d}: files {sorted(names ^ want)[:5]} differ from the expected sample set")
    if set(os.listdir(os.path.join(data_root, "samples", dataset_id))) != {SERIES}:
        die("unexpected series directories in the sample tree")
    total_bytes = 0
    counts = []
    for state in sorted(res):
        row = by_state[state]
        raw, nulls, _sc = decode_state_raw(res, download_dir, state)
        kept, minus1, other = verify_filter(raw)
        path = os.path.join(data_root, row["sample_path"])
        with open(path, "rb") as fh:
            got = fh.read()
        if got != kept:
            die(f"{row['sample_path']}: bytes differ from the re-decoded, re-filtered column")
        n = len(kept) // 8
        checks = {
            "dataset_id": dataset_id, "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "float_format": "ieee754", "sample_size_bytes": len(kept),
            "value_count": n, "null_count": nulls, "sentinel_minus1_count": minus1,
            "other_nonpositive_count": other, "source_field": COLUMN, "source_etag": res[state]["etag"],
            "source_url": BASE_URL + res[state]["key"],
            "sha256": hashlib.sha256(kept).hexdigest(), "source_rows": res[state]["num_rows"],
            "sample_path": f"samples/{dataset_id}/{SERIES}/state_{state}.f64",
        }
        for k, v in checks.items():
            if row.get(k) != v:
                die(f"{row['sample_path']}: index {k}={row.get(k)!r}, expected {v!r}")
        if n + nulls + minus1 + other != res[state]["num_rows"]:
            die(f"{state}: kept + dropped != file rows")
        # min/max straight from the stored '<d' bytes of the sample file
        vals = [v for (v,) in struct.iter_unpack("<d", got)]
        if min(vals) != row["min"] or max(vals) != row["max"]:
            die(f"{state}: index min/max {row['min']!r}/{row['max']!r} != stored {min(vals)!r}/{max(vals)!r}")
        if not all(v > 0.0 and math.isfinite(v) for v in vals):
            die(f"{state}: sample holds a non-positive or non-finite value")
        st = sample_stats(got)
        for k, v in st.items():
            if row.get(k) != v:
                die(f"{row['sample_path']}: index {k}={row.get(k)!r}, recomputed {v!r}")
        # degeneracy / plausibility
        if n < 50:
            die(f"{state}: only {n} values")
        if st["distinct_values"] < 20 or st["min"] == st["max"]:
            die(f"{state}: degenerate ({st['distinct_values']} distinct values)")
        if st["top_value_share"] >= 0.5:
            die(f"{state}: one value holds {st['top_value_share']:.1%} of the sample")
        if minus1 + other > 0.25 * res[state]["num_rows"]:
            die(f"{state}: {minus1 + other} dropped non-positive rows exceed 25% of the file")
        med = statistics.median(vals)
        if not (1.0 <= med <= 200.0):
            die(f"{state}: median capacity {med} kW outside the plausible distributed-PV range")
        total_bytes += len(kept)
        counts.append(n)
        print(f"verify {state} ok kept={n} median_kw={med}")
    if statistics.median(counts) < 1000 or sum(counts) < 10000:
        die(f"floors not met: median {statistics.median(counts)}, total {sum(counts)}")
    if total_bytes > PRIMARY_CAP:
        die(f"primary bytes {total_bytes} exceed the 1 GB cap")
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    s = mseries.get(SERIES)
    if s is None:
        die(f"manifest lacks series {SERIES}")
    if len(mseries) != 1:
        die("manifest declares series other than the single primary")
    if s.get("sample_count") != len(counts) or s.get("total_size_bytes") != total_bytes:
        die(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
            f"!= realized {len(counts)}/{total_bytes}")
    print(f"verify ok samples={len(counts)} values={sum(counts)} bytes={total_bytes} "
          f"median_values={statistics.median(counts)}")


def main(argv):
    if len(argv) < 2:
        die(__doc__)
    cmd, args = argv[1], argv[2:]
    table = {
        "pin": (cmd_pin, 5),
        "plan": (cmd_plan, 3),
        "check-state": (cmd_check_state, 3),
        "build": (cmd_build, 3),
        "verify": (cmd_verify, 4),
    }
    if cmd not in table or len(args) != table[cmd][1]:
        die(__doc__)
    try:
        table[cmd][0](*args)
    except ttspq.ParquetError as exc:
        die(str(exc))


if __name__ == "__main__":
    main(sys.argv)
