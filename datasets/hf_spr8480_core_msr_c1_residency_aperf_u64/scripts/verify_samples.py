#!/usr/bin/env python3
"""Independent re-derivation of every sample, index row and manifest count.

Unlike the streaming build (row-by-row accumulation per round), this decodes
each file's columns in full and slices the present counter values by
definition-level prefix counts at round / core-run boundaries. It re-applies
the same selection rule (median within-core interval 0.5 s +- 0.01 s, >= 1,000
values, counter changes in >= 10% of within-core steps, not constant), checks
sort order and counter monotonicity, and compares bytes, SHA-256 and index
fields with the built output.
"""

import argparse
import hashlib
import json
import os
import sys
import tomllib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sprpq as P  # noqa: E402

DATASET_ID = "hf_spr8480_core_msr_c1_residency_aperf_u64"
SERIES = {"core_c1_residency_u64": "C1", "core_aperf_u64": "aperf"}


def fail(msg):
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def middle(xs):
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return None
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def load_columns(path):
    cols = {"round_id": array("i"), "core": array("i"), "t": array("d")}
    counters = {c: (bytearray(), array("q")) for c in SERIES.values()}
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        leaves = P.schema_leaves(meta)
        names = list(cols) + list(counters)
        for nrows, ch in P.column_chunks(meta, names):
            for c in names:
                defs, vals = P.decode_chunk(P.read_chunk(fh, ch[c]), ch[c], leaves[c][1])
                if c in cols:
                    if len(vals) != nrows:
                        fail(f"{path}: nulls in {c}")
                    cols[c].extend(vals)
                else:
                    counters[c][0].extend(defs)
                    counters[c][1].extend(vals)
    return cols, counters


def derive(path, family):
    cols, counters = load_columns(path)
    rid, core, t = cols["round_id"], cols["core"], cols["t"]
    n = len(rid)
    if any(b < a for a, b in zip(rid, rid[1:])):
        fail(f"{path}: round_id decreases")
    bounds = [0] + [i for i in range(1, n) if rid[i] != rid[i - 1]] + [n]
    for c, (defs, vals) in counters.items():
        if defs.count(1) != len(vals):
            fail(f"{path}: {c} definition levels disagree with value count")

    out = {}
    pos = {c: 0 for c in counters}  # running present index
    for r in range(len(bounds) - 1):
        a, b = bounds[r], bounds[r + 1]
        runs = [a] + [i for i in range(a + 1, b) if core[i] != core[i - 1]] + [b]
        seen_cores = [core[x] for x in runs[:-1]]
        if any(y <= x for x, y in zip(seen_cores, seen_cores[1:])):
            fail(f"{path}: round {rid[a]} cores not strictly ascending by run")
        dts = []
        for k in range(len(runs) - 1):
            ts = t[runs[k] : runs[k + 1]]
            for x, y in zip(ts, ts[1:]):
                if y <= x:
                    fail(f"{path}: round {rid[a]} core {core[runs[k]]} t not increasing")
                dts.append(y - x)
        med = middle(dts)
        res = {"round_id": rid[a], "rows_in_round": b - a, "cores": len(runs) - 1,
               "median_dt_s": round(med, 6) if med is not None else None, "series": {}}
        for sid, c in SERIES.items():
            defs, vals = counters[c]
            start = pos[c]
            run_lengths = []
            steps = changes = 0
            p = start
            for k in range(len(runs) - 1):
                m = defs.count(1, runs[k], runs[k + 1])
                seg = vals[p : p + m]
                for x, y in zip(seg, seg[1:]):
                    if y < x:
                        fail(f"{path}: round {rid[a]} {c} decreases within core {core[runs[k]]}")
                    steps += 1
                    if y != x:
                        changes += 1
                run_lengths.append(m)
                p += m
            pos[c] = p
            seg = vals[start:p]
            if len(seg) and min(seg) < 0:
                fail(f"{path}: {c} value >= 2**63")
            res["series"][sid] = {"values": seg, "core_run_lengths": run_lengths,
                                  "nulls_dropped": (b - a) - (p - start),
                                  "change_fraction": round(changes / steps, 6) if steps else 0.0}
        keep = med is not None and abs(med - 0.5) <= 0.01
        for s in res["series"].values():
            v = s["values"]
            if len(v) < 1000 or s["change_fraction"] < 0.10 or min(v) == max(v):
                keep = False
        res["keep"] = keep
        out[(family, rid[a])] = res
    for c in counters:
        if pos[c] != len(counters[c][1]):
            fail(f"{path}: {c} present values not fully consumed")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    data_root, recipe_dir = a.data_root, a.recipe_dir
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(line) for line in open(idx_path)]
    by_key = {(r["series_id"], r["workload_family"], r["round_id"]): r for r in index}
    if len(by_key) != len(index):
        fail("duplicate index rows")
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    for r in index:
        for k in required:
            if k not in r:
                fail(f"index row lacks {k}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, "uint", 64, "little", 8):
            fail(f"index row has wrong type fields: {r['sample_path']}")
    header = None
    resources = []
    with open(os.path.join(recipe_dir, "resources.tsv")) as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if header is None:
                header = parts
                continue
            if len(parts) == len(header):
                resources.append(dict(zip(header, parts)))
    matched = set()
    kept_total = excluded_total = 0
    for res in resources:
        path = os.path.join(data_root, "downloads", DATASET_ID, res["file"])
        rounds = derive(path, res["family"])
        for (family, rid), info in rounds.items():
            if not info["keep"]:
                excluded_total += 1
                for sid in SERIES:
                    if (sid, family, rid) in by_key:
                        fail(f"round {family}/{rid} should be excluded but is indexed")
                continue
            kept_total += 1
            for sid in SERIES:
                row = by_key.get((sid, family, rid))
                if row is None:
                    fail(f"missing sample {sid} {family}/{rid}")
                s = info["series"][sid]
                vals = array("Q", s["values"])
                if sys.byteorder != "little":
                    vals.byteswap()
                blob = vals.tobytes()
                sha = hashlib.sha256(blob).hexdigest()
                disk = open(os.path.join(data_root, row["sample_path"]), "rb").read()
                if disk != blob or row["sha256"] != sha:
                    fail(f"sample bytes differ for {row['sample_path']}")
                checks = {
                    "sample_size_bytes": len(blob), "value_count": len(blob) // 8,
                    "min": min(s["values"]), "max": max(s["values"]),
                    "core_run_lengths": s["core_run_lengths"], "nulls_dropped": s["nulls_dropped"],
                    "change_fraction": s["change_fraction"], "median_dt_s": info["median_dt_s"],
                    "cores": info["cores"], "rows_in_round": info["rows_in_round"],
                    "source_field": SERIES[sid], "source_file": res["file"],
                }
                for k, v in checks.items():
                    if row.get(k) != v:
                        fail(f"{row['sample_path']}: index {k}={row.get(k)!r} != derived {v!r}")
                if row["sample_path"] != f"samples/{DATASET_ID}/{sid}/{family}/round_{rid:06d}.bin":
                    fail(f"unexpected sample path {row['sample_path']}")
                matched.add((sid, family, rid))
    if matched != set(by_key):
        fail(f"index has {len(set(by_key) - matched)} rows without a derived sample")
    # no stray files under samples/
    on_disk = set()
    for root, _, files in os.walk(os.path.join(data_root, "samples", DATASET_ID)):
        for f in files:
            on_disk.add(os.path.relpath(os.path.join(root, f), data_root))
    if on_disk != {r["sample_path"] for r in index}:
        fail("samples directory and index disagree")
    # manifest counts and floors
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid in SERIES:
        rows = [r for r in index if r["series_id"] == sid]
        vc = sorted(r["value_count"] for r in rows)
        total_bytes = sum(r["sample_size_bytes"] for r in rows)
        m = mseries.get(sid)
        if m is None:
            fail(f"manifest lacks series {sid}")
        if m["sample_count"] != len(rows) or m["total_size_bytes"] != total_bytes:
            fail(f"manifest {sid}: sample_count/total_size_bytes {m['sample_count']}/{m['total_size_bytes']} "
                 f"!= realized {len(rows)}/{total_bytes}")
        median = vc[len(vc) // 2] if len(vc) % 2 else (vc[len(vc) // 2 - 1] + vc[len(vc) // 2]) / 2
        if sum(vc) < 10000 or median < 1000:
            fail(f"{sid} below floor: total {sum(vc)} median {median}")
        distinct_shas = len({r["sha256"] for r in rows})
        if distinct_shas != len(rows):
            fail(f"{sid}: duplicate samples")
        print(f"verify_series {sid} samples={len(rows)} values={sum(vc)} bytes={total_bytes} median={median}")
    print(f"verify_ok kept_rounds={kept_total} excluded_rounds={excluded_total} index_rows={len(index)}")


if __name__ == "__main__":
    main()
