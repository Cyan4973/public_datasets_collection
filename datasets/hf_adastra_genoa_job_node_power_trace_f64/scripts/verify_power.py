"""Independent verification of the Adastra GENOA job node power samples (no network).

Re-decodes every downloaded column chunk with adastra_pq (validated by the synthetic self-test),
then re-implements the row split and the selection WITHOUT adastra_power.select_row_group /
adastra_pq.split_lists: it walks the repetition/definition levels itself. For each expected job
it checks that the sample file exists and equals the little-endian float64 bytes of the source
list, and that the index row agrees (paths, sizes, counts, min/max from the stored float64,
sha256). It also rejects extra files, NaN/inf/non-positive values, constant samples, and checks
the manifest totals and the repository floors.

usage: verify_power.py DATA_ROOT RECIPE_DIR
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adastra_pq as pq  # noqa: E402

DATASET_ID = "hf_adastra_genoa_job_node_power_trace_f64"
SERIES_ID = "node_power_w_f64"
POWER_COL = "node_power_consumption.list.element"
MIN_STEPS = 1000
MAX_W = 5000.0


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def decode(dldir, leaves, rg, i, path, tag):
    el, r, d = leaves[path]
    buf = (dldir / f"rg{i:02d}.{tag}.bin").read_bytes()
    return pq.read_chunk_levels(buf, rg["columns"][path], el, r, d)


def per_row(vals, defs, nrows):
    if len(defs) != nrows:
        fail(f"selector level count {len(defs)} != {nrows}")
    out, j = [], 0
    for dl in defs:
        if dl == 1:
            out.append(vals[j])
            j += 1
        else:
            out.append(None)
    if j != len(vals):
        fail("selector values left over")
    return out


def expected_jobs(dldir):
    meta = pq.parse_footer((dldir / "footer.bin").read_bytes())
    leaves = pq.leaf_levels(meta)
    rgs = pq.row_groups(meta)
    jobs = []
    for i, rg in enumerate(rgs):
        n = rg["num_rows"]
        pv, _, pd = decode(dldir, leaves, rg, i, "partition", "partition")
        part = per_row(pv, pd, n)
        if b"genoa" not in part:
            if (dldir / f"rg{i:02d}.node_power_consumption.bin").exists():
                fail(f"rg{i}: power chunk downloaded for a row group without genoa rows")
            continue
        nv_, _, nd = decode(dldir, leaves, rg, i, "num_nodes_alloc", "num_nodes_alloc")
        nodes = per_row(nv_, nd, n)
        jv, _, jd = decode(dldir, leaves, rg, i, "job_id", "job_id")
        jid = per_row(jv, jd, n)
        vals, reps, defs = decode(dldir, leaves, rg, i, POWER_COL, "node_power_consumption")
        # own level walk: row k spans level entries [starts[k], starts[k+1])
        starts = [p for p, r in enumerate(reps) if r == 0]
        if len(starts) != n:
            fail(f"rg{i}: {len(starts)} list starts != {n} rows")
        starts.append(len(reps))
        leaf = 0
        for k in range(n):
            lo, hi = starts[k], starts[k + 1]
            d = defs[lo:hi]
            ndef = d.count(3)
            seg = vals[leaf : leaf + ndef]
            leaf += ndef
            if part[k] != b"genoa" or nodes[k] != 1:
                continue
            if d[0] in (0, 1):  # null or empty list
                if hi - lo != 1:
                    fail(f"rg{i} row {k}: null/empty list with continuation levels")
                continue
            if ndef != hi - lo:  # null element present
                continue
            if ndef < MIN_STEPS:
                continue
            if not all(math.isfinite(x) and 0.0 < x < MAX_W for x in seg):
                continue
            if min(seg) == max(seg):
                continue
            jobs.append((int(jid[k]), i, k, seg))
        if leaf != len(vals):
            fail(f"rg{i}: {len(vals) - leaf} leaf values unaccounted")
    return jobs


def main():
    if len(sys.argv) != 3:
        fail(__doc__)
    root, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    dldir = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    jobs = expected_jobs(dldir)
    if not jobs:
        fail("no expected jobs")
    rows = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    if len(rows) != len(jobs):
        fail(f"index has {len(rows)} rows, re-derivation expects {len(jobs)}")
    files = sorted(p.name for p in sdir.iterdir())
    if len(files) != len(jobs) or any(not f.endswith(".bin") for f in files):
        fail(f"sample directory holds {len(files)} entries, expected {len(jobs)} .bin files")
    if len({j[0] for j in jobs}) != len(jobs):
        fail("duplicate job_id among selected jobs")
    total_vals = 0
    counts = []
    gmin, gmax = math.inf, -math.inf
    for (jid, i, k, seg), row in zip(jobs, rows):
        name = f"job{jid}.bin"
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        expect_bytes = struct.pack(f"<{len(seg)}d", *seg)
        data = (root / rel).read_bytes()
        if data != expect_bytes:
            fail(f"{rel}: bytes differ from the re-derived source list")
        stored = array("d")
        stored.frombytes(data)
        if sys.byteorder != "little":  # pragma: no cover
            stored.byteswap()
        if len(set(stored)) < 2:
            fail(f"{rel}: constant sample")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(data),
            "value_count": len(seg), "job_id": jid, "row_group": i, "row_in_row_group": k,
            "min": min(stored), "max": max(stored), "sha256": hashlib.sha256(data).hexdigest(),
        }
        for key, v in want.items():
            if row.get(key) != v:
                fail(f"{rel}: index field {key}={row.get(key)!r} != {v!r}")
        total_vals += len(seg)
        counts.append(len(seg))
        gmin, gmax = min(gmin, want["min"]), max(gmax, want["max"])
    counts.sort()
    m = len(counts)
    median = counts[m // 2] if m % 2 else (counts[m // 2 - 1] + counts[m // 2]) / 2
    total_bytes = 8 * total_vals
    if total_vals < 10_000 and total_bytes < 100_000:
        fail("aggregate floor not met")
    if median < 1000:
        fail(f"median sample {median} values < 1000")
    if total_bytes > 1_000_000_000:
        fail(f"primary bytes {total_bytes} exceed 1 GB")
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one node_power_w_f64 series")
    s = series[0]
    if s["sample_count"] != m or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {m}/{total_bytes}")
    print(f"verify ok samples={m} values={total_vals} bytes={total_bytes} median_values={median} "
          f"min_values={counts[0]} max_values={counts[-1]} value_min={gmin!r} value_max={gmax!r}")


if __name__ == "__main__":
    main()
