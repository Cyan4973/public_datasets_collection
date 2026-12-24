#!/usr/bin/env python3
"""Derive the pinned footer and column-chunk lists from the Hugging Face tree
listings and the Parquet footers of GoldenCheetah/opendata-test.

usage: select_chunks.py <scratch dir> <out footers.tsv> <out sources.tsv>

<scratch dir> holds tree_timeseries.json, tree_activities.json (HF tree API at
the pinned revision) and <subdir>_<part>.tail files, each exactly the footer
tail (<thrift FileMetaData><u32 length><PAR1>) of one part file.

Selection rule (timeseries):
  1. Walk every timeseries part file in name order and every row group in
     file order. Row-group statistics give the min and max athlete_id (the
     table is sorted by athlete_id and each athlete lives in one file).
  2. A row group is a candidate when it holds the start of at least one
     athlete: its min athlete differs from the previous row group's max
     athlete in the same file (always true for row group 0), or its min and
     max athletes differ. Each athlete therefore contributes at most the row
     group holding its first rows, which caps prolific athletes.
  3. Candidates whose min athlete_id sorts at or below CADENCE_MAX_ATHLETE
     (the largest athlete UUID of the accepted goldencheetah_opendata_cycling_
     cadence_u8 recipe) are dropped, so every athlete in a selected row group
     sorts above every cadence athlete.
  4. Every STRIDE-th remaining candidate is taken (indices 0, STRIDE, ...).
For each selected row group two byte ranges are pinned: `ids_time` (the
contiguous athlete_id, activity_id and time_s column chunks) and `power`
(the power_w column chunk).

Activities: for every activities row group whose max athlete_id sorts above
CADENCE_MAX_ATHLETE, one `act_meta` range is pinned: the contiguous
athlete_id, activity_id, start_time_utc, utc_offset_minutes, sport and
data_flags column chunks (utc_offset_minutes rides along but is not decoded).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gcpq  # noqa: E402

REVISION = "351f8bcbc501db27c3b9b81a91752d6da4d4a3fc"
CADENCE_MAX_ATHLETE = "1aeefbc8-3c6f-4b93-adca-0646880c3607"
STRIDE = 14
TS_IDS = ["athlete_id", "activity_id", "time_s"]
TS_POWER = "power_w"
ACT_COLS = ["athlete_id", "activity_id", "start_time_utc", "utc_offset_minutes", "sport", "data_flags"]


def contiguous(cols, names):
    start = cols[names[0]]["start"]
    pos = start
    for n in names:
        c = cols[n]
        if c["start"] != pos:
            raise SystemExit(f"columns {names} are not contiguous at {n}")
        pos = c["start"] + c["length"]
    return start, pos - start


def main():
    scratch, out_footers, out_sources = sys.argv[1:4]
    footers = []
    sources = []
    n_cand = 0
    cand = []
    for sub in ("timeseries", "activities"):
        tree = json.load(open(os.path.join(scratch, f"tree_{sub}.json")))
        files = sorted((t for t in tree if t["type"] == "file" and t["path"].endswith(".parquet")), key=lambda t: t["path"])
        for t in files:
            part = os.path.basename(t["path"])[: -len(".parquet")]
            tail = open(os.path.join(scratch, f"{sub}_{part}.tail"), "rb").read()
            meta = gcpq.read_footer(tail)
            footers.append([sub, part, str(t["size"]), t["lfs"]["oid"], str(len(tail)), hashlib.sha256(tail).hexdigest(), str(len(meta[4]))])
            if sub == "timeseries":
                rgs = gcpq.row_groups(meta, TS_IDS + [TS_POWER])
                prev_max = None
                for i, rg in enumerate(rgs):
                    a = rg["cols"]["athlete_id"]
                    mn, mx = a["min"].decode(), a["max"].decode()
                    if prev_max is not None and mn < prev_max:
                        raise SystemExit(f"{part} row group {i} breaks athlete_id order")
                    starts = prev_max is None or mn != prev_max or mn != mx
                    prev_max = mx
                    if starts:
                        n_cand += 1
                        if mn > CADENCE_MAX_ATHLETE:
                            cand.append((part, i, rg))
            else:
                rgs = gcpq.row_groups(meta, ACT_COLS)
                for i, rg in enumerate(rgs):
                    if rg["cols"]["athlete_id"]["max"].decode() <= CADENCE_MAX_ATHLETE:
                        continue
                    off, ln = contiguous(rg["cols"], ACT_COLS)
                    sources.append(["activities", part, str(i), "act_meta", str(off), str(ln), str(rg["num_rows"]), "-"])
    ts_sources = []
    for part, i, rg in cand[::STRIDE]:
        off, ln = contiguous(rg["cols"], TS_IDS)
        ts_sources.append(["timeseries", part, str(i), "ids_time", str(off), str(ln), str(rg["num_rows"]), "-"])
        p = rg["cols"][TS_POWER]
        ts_sources.append(["timeseries", part, str(i), "power", str(p["start"]), str(p["length"]), str(rg["num_rows"]), "-"])
    sources = ts_sources + sources
    with open(out_footers, "w") as f:
        f.write("subdir\tpart\tfile_size\tlfs_sha256\tfooter_bytes\tfooter_sha256\tnum_row_groups\n")
        for r in footers:
            f.write("\t".join(r) + "\n")
    with open(out_sources, "w") as f:
        f.write("subdir\tpart\trow_group\tkind\toffset\tlength\tnum_rows\tsha256\n")
        for r in sources:
            f.write("\t".join(r) + "\n")
    nts = len(ts_sources) // 2
    print(f"candidates {n_cand}, above cadence range {len(cand)}, selected {nts} timeseries row groups, "
          f"{len(sources) - 2 * nts} activities row groups, "
          f"{sum(int(r[5]) for r in sources)} chunk bytes, {sum(int(r[4]) for r in footers)} footer bytes")


if __name__ == "__main__":
    main()
