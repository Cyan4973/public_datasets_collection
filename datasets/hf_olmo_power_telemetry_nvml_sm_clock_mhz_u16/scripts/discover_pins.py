#!/usr/bin/env python3
"""Turn discover.sh scratch (catalog, tree listings, footer tails) into
pins.tsv and chunks.tsv.

Selection rule (documented in README/manifest), decided from catalog/runs.parquet:
  * keep a run when cluster == "ai2/holmes" (NVIDIA B300 SXM6 AC, 1,100 W cap),
    architecture != "calibration", telemetry_mode == "tier1", and its catalog
    notes do not describe a controlled worker fault;
  * exclude_jupiter: ai2/jupiter-cirrascale-2 runs (H100: a different SKU whose
    SM clock bins are 15 MHz apart, 345-1980 MHz, vs ~7.5 MHz, 120-2032 MHz on
    the B300; a different clock lattice, so not mixed into this series);
  * exclude_calibration: the synthetic BF16 GEMM duty staircases;
  * exclude_full_mirror: telemetry_mode == "full" diagnostics (Flight Recorder
    drain steps every 10 steps; their tier1 baselines are kept);
  * exclude_fault: the controlled mid-step worker kill + 90 s idle cliff +
    restart run.
The rule is identical to the staging sibling hf_olmo_power_telemetry_nvml_gpu_
power_mw_u32 so the family stays on one run set. None of the kept runs locks
GPU clocks (the v8-freq-mb* runs sweep microbatches per step, not clocks).

usage: discover_pins.py SCRATCH PINS_OUT CHUNKS_OUT
"""

import hashlib
import json
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import olmopq as P  # noqa: E402

COLUMNS = ["node", "gpu", "t_mono_ns", "sm_clock_mhz"]
EXPECTED_TYPES = {"node": P.BYTE_ARRAY, "gpu": P.INT64, "t_mono_ns": P.INT64, "sm_clock_mhz": P.DOUBLE}
FILE = "gpu_telemetry_20hz.parquet"
HOLMES_GPU = b"NVIDIA B300 SXM6 AC"


def read_catalog(path):
    names = ["run", "cluster", "architecture", "telemetry_mode", "gpu_name", "notes", "num_nodes"]
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        leaves = P.schema_leaves(meta)
        cols = {n: [] for n in names}
        for _, cc in P.column_chunks(meta, names):
            for n in names:
                defs, vals = P.decode_chunk(P.read_chunk(fh, cc[n]), cc[n], leaves[n][1])
                it = iter(vals)
                cols[n] += [next(it) if d else None for d in defs]
    out = {}
    for i, run in enumerate(cols["run"]):
        out[run.decode()] = {n: (cols[n][i] or b"").decode() for n in names[1:-1]}
        out[run.decode()]["num_nodes"] = cols["num_nodes"][i]
    return out


def decision(cat):
    if cat["architecture"] == "calibration":
        return "exclude_calibration"
    if cat["cluster"] != "ai2/holmes":
        return "exclude_jupiter"
    if cat["gpu_name"] != HOLMES_GPU.decode():
        raise SystemExit(f"holmes run with unexpected GPU {cat['gpu_name']}")
    if cat["telemetry_mode"] != "tier1":
        return "exclude_full_mirror"
    # word match: "default CE" in the 1-node baseline notes must not match
    if re.search(r"\bfault\b", cat["notes"].lower()):
        return "exclude_fault"
    return "keep"


def main():
    scratch, pins_out, chunks_out = sys.argv[1:4]
    catalog = read_catalog(os.path.join(scratch, "runs.parquet"))
    runs = open(os.path.join(scratch, "runs.txt")).read().split()
    if sorted(runs) != sorted(catalog):
        raise SystemExit("runs/ directories and catalog runs differ")
    old_sha = {}
    if os.path.exists(chunks_out):
        for line in open(chunks_out):
            f = line.rstrip("\n").split("\t")
            if f[0] != "run" and len(f) >= 6 and f[5] not in ("", "-"):
                old_sha[tuple(f[:5])] = f[5]
    pins = []
    chunks = []
    for run in runs:
        entries = json.load(open(os.path.join(scratch, "tree", f"{run}.json")))
        ent = [e for e in entries if e["path"] == f"runs/{run}/{FILE}"]
        if len(ent) != 1:
            raise SystemExit(f"{run}: {FILE} missing from tree listing")
        size = ent[0]["size"]
        sha = ent[0]["lfs"]["oid"]
        tail = open(os.path.join(scratch, "footers", f"{run}.tail"), "rb").read()
        meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
        footer = tail[len(tail) - 8 - meta_len :]
        meta = P.read_footer(footer)
        leaves = P.schema_leaves(meta)
        for c in COLUMNS:
            if leaves.get(c, (None,))[0] != EXPECTED_TYPES[c]:
                raise SystemExit(f"{run}: column {c} has unexpected type {leaves.get(c)}")
        rgs = P.column_chunks(meta, COLUMNS)
        nrows = meta[3]
        if sum(r[0] for r in rgs) != nrows:
            raise SystemExit(f"{run}: row-group rows do not sum to num_rows")
        dec = decision(catalog[run])
        chunk_bytes = 0
        for rg_no, (rg_rows, cols) in enumerate(rgs):
            for c in COLUMNS:
                info = cols[c]
                if info["start"] + info["length"] > size - 8 - meta_len:
                    raise SystemExit(f"{run}: chunk {c} overlaps the footer")
                if info["codec"] not in (0, 6):
                    raise SystemExit(f"{run}: unsupported codec {info['codec']}")
                chunk_bytes += info["length"]
                if dec == "keep":
                    key = (run, str(rg_no), c, str(info["start"]), str(info["length"]))
                    chunks.append(key + (old_sha.get(key, "-"),))  # "-" = not pinned yet
        pins.append((run, dec, size, sha, meta_len + 8, hashlib.sha256(footer).hexdigest(), nrows,
                     len(rgs), chunk_bytes, catalog[run]["num_nodes"], catalog[run]["cluster"], meta.get(6, b"").decode()))
    with open(pins_out, "w") as fh:
        fh.write("run\tdecision\tsize_bytes\tsha256\tfooter_bytes\tfooter_sha256\tnum_rows\trow_groups"
                 "\tchunk_bytes\tnum_nodes\tcluster\tcreated_by\n")
        for r in pins:
            fh.write("\t".join(str(x) for x in r) + "\n")
    with open(chunks_out, "w") as fh:
        fh.write("run\trow_group\tcolumn\toffset\tlength\tsha256\n")
        for r in chunks:
            fh.write("\t".join(r) + "\n")
    keep = [r for r in pins if r[1] == "keep"]
    print(f"runs={len(pins)} keep={len(keep)} keep_file_bytes={sum(r[2] for r in keep)} "
          f"keep_rows={sum(r[6] for r in keep)} keep_chunk_bytes={sum(r[8] for r in keep)} "
          f"keep_footer_bytes={sum(r[4] for r in keep)} max_row_groups={max(r[7] for r in keep)}")


if __name__ == "__main__":
    main()
