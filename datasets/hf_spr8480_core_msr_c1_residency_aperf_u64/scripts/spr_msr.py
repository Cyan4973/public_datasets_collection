#!/usr/bin/env python3
"""Sapphire Rapids per-core MSR counters: preflight and build.

  spr_msr.py preflight --file F --rows N --row-groups G
  spr_msr.py build --data-root D --recipe-dir R

The build streams the pinned *_core.parquet files row group by row group
(rounds may span row groups; at most one round is open at a time), checks the
documented sort order (round_id, then core, then t), keeps every round whose
median within-core sampling interval is 0.5 s, and writes one little-endian
uint64 sample per kept round for each of the two counters (C1, aperf), values
in stored [core][t] order with null reads dropped.
"""

import argparse
import hashlib
import json
import os
import statistics
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sprpq as P  # noqa: E402

DATASET_ID = "hf_spr8480_core_msr_c1_residency_aperf_u64"
COLS = ["round_id", "t", "core", "C1", "aperf"]
# series id -> parquet column
SERIES = {"core_c1_residency_u64": "C1", "core_aperf_u64": "aperf"}
CADENCE_S = 0.5
CADENCE_TOL_S = 0.01
MIN_VALUES = 1000
MIN_CHANGE_FRACTION = 0.10
U64 = (1 << 64) - 1
EXPECTED_SCHEMA = {
    # name: (physical type, logical int bit width or None)
    "round_id": (1, 32),
    "t": (5, None),
    "core": (1, 8),
    "C1": (2, 64),
    "aperf": (2, 64),
}


class BuildError(Exception):
    pass


def log(msg):
    print(msg, flush=True)


def load_resources(recipe_dir):
    out = []
    with open(os.path.join(recipe_dir, "resources.tsv")) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            row = dict(zip(header, line.rstrip("\n").split("\t")))
            row["size"] = int(row["size"])
            row["rows"] = int(row["rows"])
            row["row_groups"] = int(row["row_groups"])
            out.append(row)
    return out


# ------------------------------------------------------------- footer checks


def check_schema(meta):
    els = {el[4].decode(): el for el in meta[2][1:]}
    for name, (ptype, bits) in EXPECTED_SCHEMA.items():
        el = els.get(name)
        if el is None:
            raise BuildError(f"schema lacks column {name}")
        if el.get(1) != ptype:
            raise BuildError(f"column {name} physical type {el.get(1)} != {ptype}")
        if el.get(5):
            raise BuildError(f"column {name} is nested")
        if bits is not None:
            it = (el.get(10) or {}).get(10)
            if not it or it.get(1) != bits or it.get(2) is not False:
                raise BuildError(f"column {name} is not an unsigned {bits}-bit integer: {el.get(10)}")
    return P.schema_leaves(meta)


def stat_value(raw, ptype):
    if raw is None:
        return None
    if ptype == 1:
        return struct.unpack("<i", raw)[0]
    if ptype == 2:
        return struct.unpack("<Q", raw)[0]
    if ptype == 5:
        return struct.unpack("<d", raw)[0]
    raise BuildError(f"no stat decoder for type {ptype}")


def chunk_stats(meta):
    """Per row group {column: (min, max, null_count)} from the footer."""
    out = []
    for rg in meta[4]:
        d = {}
        for cc in rg[1]:
            md = cc[3]
            name = ".".join(p.decode() for p in md[3])
            if name not in EXPECTED_SCHEMA:
                continue
            st = md.get(12) or {}
            d[name] = (stat_value(st.get(6), md[1]), stat_value(st.get(5), md[1]), st.get(3))
        out.append(d)
    return out


def preflight(path, rows, row_groups):
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
    check_schema(meta)
    if meta[3] != rows:
        raise BuildError(f"{path}: {meta[3]} rows, expected {rows}")
    if len(meta[4]) != row_groups:
        raise BuildError(f"{path}: {len(meta[4])} row groups, expected {row_groups}")
    chunks = P.column_chunks(meta, COLS)
    for nrows, cols in chunks:
        for c in COLS:
            if cols[c]["codec"] not in (0, 6):
                raise BuildError(f"{path}: column {c} uses codec {cols[c]['codec']}")
            if cols[c]["num_values"] != nrows:
                raise BuildError(f"{path}: column {c} value count mismatch")
    stats = chunk_stats(meta)
    prev_max = None
    for i, st in enumerate(stats):
        for c in ("round_id", "t", "core"):
            if st[c][2] not in (0, None):
                raise BuildError(f"{path}: row group {i} column {c} has {st[c][2]} nulls")
        lo, hi = st["round_id"][0], st["round_id"][1]
        if prev_max is not None and lo < prev_max:
            raise BuildError(f"{path}: row group {i} round_id {lo} < previous max {prev_max}")
        prev_max = hi
        if not (0 <= st["core"][0] <= st["core"][1] <= 111):
            raise BuildError(f"{path}: row group {i} core range {st['core'][:2]}")
    log(f"preflight_ok {os.path.basename(path)} rows={rows} row_groups={row_groups} "
        f"round_id={stats[0]['round_id'][0]}..{stats[-1]['round_id'][1]}")


# ---------------------------------------------------------------- streaming


def iter_row_groups(path, page_stats=None):
    """Yield (rg_index, {col: (defs, values)}) after checking footer stats."""
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        leaves = check_schema(meta)
        stats = chunk_stats(meta)
        for i, (nrows, cols) in enumerate(P.column_chunks(meta, COLS)):
            out = {}
            for c in COLS:
                defs, vals = P.decode_chunk(P.read_chunk(fh, cols[c]), cols[c], leaves[c][1], page_stats)
                if len(defs) != nrows:
                    raise BuildError(f"row group {i} column {c}: {len(defs)} levels != {nrows} rows")
                lo, hi, nulls = stats[i][c]
                present = len(vals)
                if nulls is not None and nrows - present != nulls:
                    raise BuildError(f"row group {i} column {c}: {nrows - present} nulls != footer {nulls}")
                if present:
                    if c in ("C1", "aperf"):
                        if min(vals) < 0:
                            raise BuildError(f"row group {i} column {c}: value >= 2**63")
                    dmin, dmax = min(vals), max(vals)
                    if lo is not None and (dmin != lo or dmax != hi):
                        raise BuildError(f"row group {i} column {c}: decoded min/max {dmin}/{dmax} "
                                         f"!= footer {lo}/{hi}")
                out[c] = (defs, vals)
            for c in ("round_id", "t", "core"):
                if len(out[c][1]) != nrows:
                    raise BuildError(f"row group {i} column {c} has nulls")
            yield i, out


def iter_rounds(path, page_stats=None):
    """Yield (round_id, rows) per round; rows = dict of parallel lists.

    Counter columns hold None for null reads. Enforces: round_id never
    decreases; within a round core never decreases; within a core run t
    strictly increases.
    """
    cur = None
    rows = None
    finished = set()
    for _, rg in iter_row_groups(path, page_stats):
        rid_v = rg["round_id"][1]
        t_v = rg["t"][1]
        core_v = rg["core"][1]
        counters = {}
        for c in ("C1", "aperf"):
            defs, vals = rg[c]
            it = iter(vals)
            counters[c] = [next(it) if d else None for d in defs]
        for i in range(len(rid_v)):
            rid = rid_v[i]
            if rid != cur:
                if cur is not None:
                    if rid < cur or rid in finished:
                        raise BuildError(f"round_id order broken: {rid} after {cur}")
                    finished.add(cur)
                    yield cur, rows
                cur = rid
                rows = {"core": [], "t": [], "C1": [], "aperf": []}
            core = core_v[i]
            t = t_v[i]
            if rows["core"]:
                pc = rows["core"][-1]
                if core < pc:
                    raise BuildError(f"round {rid}: core {core} after {pc}")
                if core == pc and not t > rows["t"][-1]:
                    raise BuildError(f"round {rid} core {core}: t {t} not after {rows['t'][-1]}")
            rows["core"].append(core)
            rows["t"].append(t)
            rows["C1"].append(counters["C1"][i])
            rows["aperf"].append(counters["aperf"][i])
    if cur is not None:
        yield cur, rows


def analyse_round(rid, rows):
    """Return the round summary and per-series value arrays (no decisions)."""
    cores = rows["core"]
    n = len(cores)
    runs = []  # (core, start, end)
    s = 0
    for i in range(1, n + 1):
        if i == n or cores[i] != cores[s]:
            runs.append((cores[s], s, i))
            s = i
    dts = []
    for _, a, b in runs:
        ts = rows["t"][a:b]
        dts.extend(y - x for x, y in zip(ts, ts[1:]))
    info = {
        "round_id": rid,
        "rows_in_round": n,
        "cores": len(runs),
        "core_first": runs[0][0],
        "core_last": runs[-1][0],
        "median_dt_s": round(statistics.median(dts), 6) if dts else None,
        "t_first": min(rows["t"]),
        "t_last": max(rows["t"]),
    }
    series = {}
    for sid, col in SERIES.items():
        vals = array("Q")
        run_lengths = []
        steps = changes = nulls = 0
        for core, a, b in runs:
            seg = rows[col][a:b]
            pres = [v for v in seg if v is not None]
            nulls += len(seg) - len(pres)
            for x, y in zip(pres, pres[1:]):
                if y < x:
                    raise BuildError(f"round {rid} core {core} {col}: counter decreased {x} -> {y}")
                steps += 1
                changes += y != x
            run_lengths.append(len(pres))
            vals.extend(pres)
        series[sid] = {
            "values": vals,
            "core_run_lengths": run_lengths,
            "nulls_dropped": nulls,
            "within_core_steps": steps,
            "change_fraction": round(changes / steps, 6) if steps else 0.0,
        }
    return info, series


def decide(info, series):
    """Shared selection rule (mirrored independently in verify_samples.py)."""
    dt = info["median_dt_s"]
    if dt is None or abs(dt - CADENCE_S) > CADENCE_TOL_S:
        return f"cadence_{dt}s_not_0.5s"
    for sid, s in series.items():
        if len(s["values"]) < MIN_VALUES:
            return f"too_few_values_{sid}_{len(s['values'])}"
        if s["change_fraction"] < MIN_CHANGE_FRACTION:
            return f"plateau_dominated_{sid}_{s['change_fraction']}"
        if min(s["values"]) == max(s["values"]):
            return f"constant_{sid}"
    return None


# -------------------------------------------------------------------- build


def build(data_root, recipe_dir):
    resources = load_resources(recipe_dir)
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    samples_root = os.path.join(data_root, "samples", DATASET_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    index_rows = []
    ingest = {"files": [], "kept_rounds": 0, "excluded_rounds": []}
    for res in resources:
        path = os.path.join(dl, res["file"])
        if os.path.getsize(path) != res["size"]:
            raise BuildError(f"{path}: size mismatch (run download.sh)")
        page_stats = {}
        n_rounds = kept = 0
        cadences = {}
        rows_seen = 0
        for rid, rows in iter_rounds(path, page_stats):
            n_rounds += 1
            rows_seen += len(rows["core"])
            info, series = analyse_round(rid, rows)
            cadences[str(info["median_dt_s"])] = cadences.get(str(info["median_dt_s"]), 0) + 1
            reason = decide(info, series)
            if reason:
                ingest["excluded_rounds"].append({"family": res["family"], "round_id": rid,
                                                  "rows": info["rows_in_round"], "reason": reason})
                continue
            kept += 1
            for sid, s in series.items():
                vmin, vmax = min(s["values"]), max(s["values"])
                vals = array("Q", s["values"])
                if sys.byteorder != "little":
                    vals.byteswap()
                blob = vals.tobytes()
                rel = f"samples/{DATASET_ID}/{sid}/{res['family']}/round_{rid:06d}.bin"
                out = os.path.join(data_root, rel)
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with open(out + ".tmp", "wb") as fh:
                    fh.write(blob)
                os.replace(out + ".tmp", out)
                index_rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": rel,
                    "numeric_kind": "uint",
                    "bit_width": 64,
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(blob),
                    "value_count": len(blob) // 8,
                    "source_file": res["file"],
                    "source_field": SERIES[sid],
                    "workload_family": res["family"],
                    **info,
                    "core_run_lengths": s["core_run_lengths"],
                    "nulls_dropped": s["nulls_dropped"],
                    "change_fraction": s["change_fraction"],
                    "min": vmin,
                    "max": vmax,
                    "sha256": hashlib.sha256(blob).hexdigest(),
                })
        if rows_seen != res["rows"]:
            raise BuildError(f"{res['file']}: streamed {rows_seen} rows, expected {res['rows']}")
        ingest["files"].append({"family": res["family"], "file": res["file"], "rows": rows_seen,
                                "rounds": n_rounds, "kept_rounds": kept,
                                "median_dt_histogram": dict(sorted(cadences.items())),
                                "page_stats": dict(sorted(page_stats.items()))})
        ingest["kept_rounds"] += kept
        log(f"file {res['file']}: rows={rows_seen} rounds={n_rounds} kept={kept} cadences={cadences}")
    if not index_rows:
        raise BuildError("no samples kept")
    index_rows.sort(key=lambda r: (r["series_id"], r["workload_family"], r["round_id"]))
    # remove stale samples not produced by this build
    produced = {os.path.join(data_root, r["sample_path"]) for r in index_rows}
    for root, _, files in os.walk(samples_root):
        for f in files:
            p = os.path.join(root, f)
            if p not in produced:
                os.remove(p)
                log(f"removed stale {p}")
    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    summary = {}
    for sid in SERIES:
        rs = [r for r in index_rows if r["series_id"] == sid]
        vc = sorted(r["value_count"] for r in rs)
        summary[sid] = {"sample_count": len(rs), "total_values": sum(vc),
                        "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
                        "median_values": statistics.median(vc), "min_values": vc[0], "max_values": vc[-1],
                        "nulls_dropped": sum(r["nulls_dropped"] for r in rs)}
    ingest["series"] = summary
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(ingest, fh, indent=1, sort_keys=True)
    for sid, s in summary.items():
        log(f"series {sid}: {json.dumps(s, sort_keys=True)}")
    log(f"excluded_rounds={len(ingest['excluded_rounds'])}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preflight")
    p.add_argument("--file", required=True)
    p.add_argument("--rows", type=int, required=True)
    p.add_argument("--row-groups", type=int, required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "preflight":
            preflight(a.file, a.rows, a.row_groups)
        else:
            build(a.data_root, a.recipe_dir)
    except (BuildError, P.ParquetError) as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
