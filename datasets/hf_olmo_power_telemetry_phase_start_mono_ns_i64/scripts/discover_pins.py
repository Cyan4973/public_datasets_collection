#!/usr/bin/env python3
"""Turn discover.sh scratch (tree listings + footer tails) into pins.tsv.

Selection rule (documented in README/manifest):
  * keep every primary `tier1` run of the pinned revision;
  * exclude the two hardware calibration staircases (`v7-calib-*`: synthetic
    BF16 GEMM duty plateaus, 6 phase rows per rank, not a training loop);
  * exclude the three mirrored `*-full` diagnostic runs (separate executions
    in POWER_TELEMETRY_MODE=full with NCCL Flight Recorder drain steps; the
    README presents them only as an overhead comparison against their tier1
    baselines, which are kept).
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import olmopq as P  # noqa: E402

COLUMNS = ["run", "node", "rank", "start_mono_ns"]


def decision(run):
    if run.startswith("v7-calib-"):
        return "exclude_calibration"
    if run.endswith("-full"):
        return "exclude_full_mirror"
    return "keep"


def main():
    scratch, out_path = sys.argv[1], sys.argv[2]
    runs = open(os.path.join(scratch, "runs.txt")).read().split()
    rows = []
    for run in runs:
        entries = json.load(open(os.path.join(scratch, "tree", f"{run}.json")))
        ph = [e for e in entries if e["path"] == f"runs/{run}/phases.parquet"]
        if len(ph) != 1:
            raise SystemExit(f"{run}: phases.parquet missing from tree listing")
        size = ph[0]["size"]
        sha = ph[0]["lfs"]["oid"]
        tail = open(os.path.join(scratch, "footers", f"{run}.tail"), "rb").read()
        meta = P.read_footer(tail)
        leaves = P.schema_leaves(meta)
        for c in COLUMNS:
            if c not in leaves:
                raise SystemExit(f"{run}: column {c} missing")
        if leaves["start_mono_ns"][0] != P.INT64 or leaves["rank"][0] != P.INT64:
            raise SystemExit(f"{run}: unexpected physical types {leaves}")
        rgs = P.column_chunks(meta, ["start_mono_ns"])
        nrows = meta[3]
        if sum(r[0] for r in rgs) != nrows:
            raise SystemExit(f"{run}: row-group rows do not sum to num_rows")
        mins = []
        maxs = []
        nulls = 0
        for _, cols in rgs:
            info = cols["start_mono_ns"]
            nulls += info["null_count"] or 0
            mins.append(int.from_bytes(info["min_value"], "little", signed=True))
            maxs.append(int.from_bytes(info["max_value"], "little", signed=True))
        rows.append((run, decision(run), size, sha, nrows, len(rgs), nulls, min(mins), max(maxs),
                     meta.get(6, b"").decode()))
    with open(out_path, "w") as fh:
        fh.write("run\tdecision\tsize_bytes\tsha256\tnum_rows\trow_groups\tstart_null_count\tstart_min\tstart_max\tcreated_by\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    keep = [r for r in rows if r[1] == "keep"]
    print(f"runs={len(rows)} keep={len(keep)} keep_bytes={sum(r[2] for r in keep)} keep_rows={sum(r[4] for r in keep)}")


if __name__ == "__main__":
    main()
