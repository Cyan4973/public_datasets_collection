#!/usr/bin/env python3
"""Build aemo_nem_next_day_offer_sparse_maxavail_mw_u16 from local members only.

For each pinned member (scripts/members.tsv) stream-decode the nested zip,
validate the SPARSE report (offer_stream.scan_lines) and write the MAXAVAIL
values of the GEN-direction D,BIDS,BIDOFFERPERIOD_SPARSE rows, in native file
order, as one raw little-endian uint16 sample per trading-day report:
samples/<id>/gen_maxavail_mw_u16/<YYYYMMDD>.bin. Writes the sample index and
filtered/<id>/ingest_stats.json. Any invalid member is fatal (no partial build).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import offer_stream  # noqa: E402

DATASET_ID = "aemo_nem_next_day_offer_sparse_maxavail_mw_u16"
SERIES_ID = "gen_maxavail_mw_u16"


def read_members(recipe_dir: str):
    rows = []
    with open(os.path.join(recipe_dir, "scripts", "members.tsv")) as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            tdate, outer, osize, member, offset, rlen, crc, isize, dsize = line.rstrip("\n").split("\t")
            rows.append(dict(trading_date=tdate, outer=outer, member=member, range_len=int(rlen),
                             crc=crc, inner_size=int(isize)))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data = args.data_root
    mem_dir = os.path.join(data, "downloads", DATASET_ID, "members")
    out_dir = os.path.join(data, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data, "index", DATASET_ID)
    filt_dir = os.path.join(data, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for stale in os.listdir(out_dir):
        if stale.endswith(".bin"):
            os.remove(os.path.join(out_dir, stale))

    members = read_members(args.recipe_dir)
    index_rows, stats = [], []
    for m in members:
        path = os.path.join(mem_dir, m["member"][:-4] + ".zipentry")
        if not os.path.isfile(path) or os.path.getsize(path) != m["range_len"]:
            raise SystemExit(f"missing or incomplete local member {path}; run download.sh")
        vals, st = offer_stream.scan_member(path, m["member"], m["crc"], m["inner_size"],
                                            m["trading_date"])
        if sys.byteorder != "little":
            vals.byteswap()
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"{m['trading_date']}.bin")
        with open(os.path.join(data, rel), "wb") as fh:
            fh.write(vals.tobytes())
        if sys.byteorder != "little":
            vals.byteswap()
        n = len(vals)
        distinct = len(set(vals))
        zeros = vals.count(0)
        index_rows.append(dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID, sample_path=rel,
            numeric_kind="uint", bit_width=16, endianness="little",
            element_size_bytes=2, sample_size_bytes=2 * n, value_count=n,
            trading_date=m["trading_date"], source_member=m["member"], source_outer_zip=m["outer"],
            min=min(vals), max=max(vals), distinct_values=distinct,
            sparse_rows=st["sparse_rows"], gen_rows=st["gen_rows"], load_rows=st["load_rows"],
            gen_duids=st["gen_duids"], load_duids=st["load_duids"], csv_size=st["csv_size"]))
        st.update(trading_date=m["trading_date"], member=m["member"], distinct_values=distinct,
                  zero_values=zeros)
        stats.append(st)
        print(f"sample {m['trading_date']} values={n} min={min(vals)} max={max(vals)} "
              f"distinct={distinct} load_rows_dropped={st['load_rows']}", flush=True)

    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    tot_v = sum(r["value_count"] for r in index_rows)
    summary = dict(samples=len(index_rows), values=tot_v, bytes=2 * tot_v,
                   load_rows_dropped=sum(s["load_rows"] for s in stats), files=stats)
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(f"samples={len(index_rows)} values={tot_v} bytes={2 * tot_v}")
    if len(index_rows) != len(members):
        raise SystemExit("sample count != pinned member count")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
