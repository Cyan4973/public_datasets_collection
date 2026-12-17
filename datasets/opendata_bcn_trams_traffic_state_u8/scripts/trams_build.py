#!/usr/bin/env python3
"""Build per-section-month uint8 estatActual timelines from the Open Data BCN
TRAMS monthly CSVs (local files only, pure standard library).

One sample = one idTram's estatActual codes over one monthly CSV, in
snapshot ('data') order. Code 0 ("sense dades", no data) is kept natively
inside retained timelines. Retention rule per (month, idTram), idTram ascending
within a month, rules applied in order:
  1. dropped_mostly_no_data: code-0 share >= 0.80
  2. dropped_short: fewer than 1,000 values
  3. dropped_low_activity: minority_share < 0.01, where minority_share is the
     sum of the counts of the codes 1..6 other than the most frequent one,
     divided by n (removes single-code, {0,2} day/night placeholder and
     mostly-closed months)
  4. dropped_duplicate: bytes identical to an already-retained section of the
     same month (lowest idTram kept)
  5. dropped_near_duplicate: differs in <= 1% of positions from an
     already-retained section of the same month
Counts per month and reason, plus [dropped, representative] pairs for rules
4-5, are written to ingest_stats.json.
"""
import argparse
import hashlib
import json
import os
import sys
from array import array

DATASET_ID = "opendata_bcn_trams_traffic_state_u8"
SERIES_ID = "estat_actual_u8"
HEADER = b"idTram,data,estatActual,estatPrevist"
MIN_VALUES = 1000
MAX_ZERO_SHARE = 0.80  # drop section-month if share of code 0 >= this
MIN_MINORITY_SHARE = 0.01  # drop if non-dominant valid codes < 1% of values
NEAR_DUP_FRACTION = 0.01  # drop if <= 1% of positions differ from a kept sample
REASONS = ("dropped_mostly_no_data", "dropped_short", "dropped_low_activity",
           "dropped_duplicate", "dropped_near_duplicate")
CODE_BYTES = {str(i).encode(): i for i in range(7)}


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def parse_month(path):
    """Return {id_tram: [ts array('q'), codes bytearray, out_of_order]} and stats.

    A snapshot block is a run of consecutive rows sharing one 'data' value; a
    block is late when its timestamp is below the largest timestamp of any
    earlier row in the file."""
    secs = {}
    rows = 0
    blocks = 0
    late_blocks = []  # [timestamp, rows]
    block_ts = None
    max_ts = -1
    in_late = False
    hist_actual = [0] * 7
    hist_prev = [0] * 7
    with open(path, "rb") as f:
        first = f.readline().rstrip(b"\r\n")
        if first.startswith(b"\xef\xbb\xbf"):
            first = first[3:]
        if first != HEADER:
            raise SystemExit(f"FATAL: {path}: unexpected header {first[:80]!r}")
        for lineno, line in enumerate(f, start=2):
            line = line.rstrip(b"\r\n")
            if not line:
                raise SystemExit(f"FATAL: {path}:{lineno}: blank line")
            parts = line.split(b",")
            if len(parts) != 4:
                raise SystemExit(f"FATAL: {path}:{lineno}: field count {len(parts)}: {line[:80]!r}")
            sid_b, ts_b, act_b, prev_b = parts
            if not sid_b.isdigit() or not ts_b.isdigit() or len(ts_b) != 14:
                raise SystemExit(f"FATAL: {path}:{lineno}: bad idTram/data {line[:80]!r}")
            act = CODE_BYTES.get(act_b)
            prev = CODE_BYTES.get(prev_b)
            if act is None or prev is None:
                raise SystemExit(f"FATAL: {path}:{lineno}: state code outside 0..6 {line[:80]!r}")
            sid = int(sid_b)
            if sid <= 0:
                raise SystemExit(f"FATAL: {path}:{lineno}: non-positive idTram")
            ts = int(ts_b)
            if ts != block_ts:
                blocks += 1
                in_late = ts < max_ts
                if in_late:
                    late_blocks.append([ts, 0])
                block_ts = ts
                if ts > max_ts:
                    max_ts = ts
            if in_late:
                late_blocks[-1][1] += 1
            entry = secs.get(sid)
            if entry is None:
                entry = [array("q"), bytearray(), False]
                secs[sid] = entry
            tsa = entry[0]
            if tsa and ts < tsa[-1]:
                entry[2] = True
            tsa.append(ts)
            entry[1].append(act)
            hist_actual[act] += 1
            hist_prev[prev] += 1
            rows += 1
    return secs, rows, hist_actual, hist_prev, blocks, late_blocks


def minority_share(codes, n):
    valid = sorted((codes.count(v) for v in range(1, 7)), reverse=True)
    return sum(valid[1:]) / n


def n_diff(a_int, b_int, n):
    x = (a_int ^ b_int).to_bytes(n, "little")
    return n - x.count(0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()

    root = args.data_root
    dl_dir = os.path.join(root, "downloads", DATASET_ID)
    out_root = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    flt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_root, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)

    stats = {"dataset_id": DATASET_ID, "retention_rule": {
        "order": list(REASONS), "max_zero_share_exclusive": MAX_ZERO_SHARE,
        "min_values": MIN_VALUES, "min_minority_share": MIN_MINORITY_SHARE,
        "near_duplicate_max_diff_fraction": NEAR_DUP_FRACTION,
        "id_tram_order": "ascending within month; lowest idTram kept as representative"},
        "months": []}
    totals = {"rows": 0, "section_months_seen": 0, "retained": 0,
              "retained_values": 0, "retained_bytes": 0, "duplicate_timestamps": 0,
              "snapshot_blocks": 0, "late_snapshot_blocks": 0,
              "retained_code_hist": [0] * 7, "all_code_hist": [0] * 7}
    for r in REASONS:
        totals[r] = 0
    dominant_shares = []
    index_path = os.path.join(idx_dir, "samples.jsonl")
    with open(index_path + ".tmp", "w", encoding="utf-8") as idx:
        for src in read_sources(args.sources):
            month = src["month"]
            path = os.path.join(dl_dir, src["filename"])
            if not os.path.isfile(path) or os.path.getsize(path) != int(src["size_bytes"]):
                raise SystemExit(f"FATAL: missing or wrong-size download {path}")
            secs, rows, hist_a, hist_p, blocks, late = parse_month(path)
            ms = {"month": month, "filename": src["filename"], "rows": rows,
                  "sections_seen": len(secs), "retained": 0, "out_of_order_sections": 0,
                  "snapshot_blocks": blocks, "late_snapshot_blocks": len(late),
                  "late_snapshot_block_list": late,
                  "duplicate_pairs": [], "near_duplicate_pairs": [],
                  "duplicate_timestamps": 0, "estatActual_hist": hist_a,
                  "estatPrevist_hist_not_emitted": hist_p,
                  "min_id_tram": min(secs) if secs else None,
                  "max_id_tram": max(secs) if secs else None}
            for r in REASONS:
                ms[r] = 0
            os.makedirs(os.path.join(out_root, month), exist_ok=True)
            kept = []  # (id_tram, bytes, int) of retained samples this month
            kept_by_bytes = {}
            for sid in sorted(secs):
                tsa, codes, ooo = secs[sid]
                if ooo:
                    ms["out_of_order_sections"] += 1
                    order = sorted(range(len(tsa)), key=tsa.__getitem__)  # stable
                    tsa = array("q", (tsa[i] for i in order))
                    codes = bytearray(codes[i] for i in order)
                dups = sum(1 for i in range(1, len(tsa)) if tsa[i] == tsa[i - 1])
                ms["duplicate_timestamps"] += dups
                n = len(codes)
                zeros = codes.count(0)
                zshare = zeros / n
                if zshare >= MAX_ZERO_SHARE:
                    ms["dropped_mostly_no_data"] += 1
                    continue
                if n < MIN_VALUES:
                    ms["dropped_short"] += 1
                    continue
                if minority_share(codes, n) < MIN_MINORITY_SHARE:
                    ms["dropped_low_activity"] += 1
                    continue
                data = bytes(codes)
                rep_sid = kept_by_bytes.get(data)
                if rep_sid is not None:
                    ms["dropped_duplicate"] += 1
                    ms["duplicate_pairs"].append([sid, rep_sid])
                    continue
                d_int = int.from_bytes(data, "little")
                limit = NEAR_DUP_FRACTION * n
                near = None
                for k_sid, k_data, k_int in kept:
                    if len(k_data) == n and n_diff(d_int, k_int, n) <= limit:
                        near = k_sid
                        break
                if near is not None:
                    ms["dropped_near_duplicate"] += 1
                    ms["near_duplicate_pairs"].append([sid, near])
                    continue
                kept.append((sid, data, d_int))
                kept_by_bytes[data] = sid
                lo, hi = min(data), max(data)
                dominant_shares.append(max(data.count(v) for v in range(7)) / n)
                rel = os.path.join("samples", DATASET_ID, SERIES_ID, month, f"tram_{sid:04d}.bin")
                with open(os.path.join(root, rel), "wb") as f:
                    f.write(data)
                for v in range(7):
                    totals["retained_code_hist"][v] += data.count(v)
                ms["retained"] += 1
                totals["retained_values"] += n
                totals["retained_bytes"] += n
                rec = {
                    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                    "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                    "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
                    "month": month, "id_tram": sid, "first_data": str(tsa[0]),
                    "last_data": str(tsa[-1]), "duplicate_timestamps": dups,
                    "zero_share": round(zshare, 6), "min": lo, "max": hi,
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
                idx.write(json.dumps(rec, sort_keys=True) + "\n")
            for k in ("rows", "retained", "duplicate_timestamps", "snapshot_blocks",
                      "late_snapshot_blocks") + REASONS:
                totals[k] += ms[k]
            totals["section_months_seen"] += ms["sections_seen"]
            for v in range(7):
                totals["all_code_hist"][v] += hist_a[v]
            stats["months"].append(ms)
            print(f"month={month} rows={rows} sections={len(secs)} retained={ms['retained']} "
                  f"no_data={ms['dropped_mostly_no_data']} short={ms['dropped_short']} "
                  f"low_activity={ms['dropped_low_activity']} dup={ms['dropped_duplicate']} "
                  f"near_dup={ms['dropped_near_duplicate']} ooo_sections={ms['out_of_order_sections']} "
                  f"late_blocks={len(late)}/{blocks} dup_ts={ms['duplicate_timestamps']}", flush=True)
            del secs
    os.replace(index_path + ".tmp", index_path)
    dominant_shares.sort()
    if dominant_shares:
        totals["median_dominant_code_share"] = round(dominant_shares[len(dominant_shares) // 2], 6)
        totals["samples_dominant_share_ge_0_8"] = sum(1 for x in dominant_shares if x >= 0.8)
    stats["totals"] = totals
    with open(os.path.join(flt_dir, "ingest_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
        f.write("\n")
    print("totals " + json.dumps(totals, sort_keys=True))
    if totals["retained"] == 0:
        raise SystemExit("FATAL: no samples retained")


if __name__ == "__main__":
    sys.exit(main())
