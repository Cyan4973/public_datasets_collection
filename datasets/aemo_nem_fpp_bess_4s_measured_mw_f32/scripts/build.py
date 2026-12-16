#!/usr/bin/env python3
"""Build aemo_nem_fpp_bess_4s_measured_mw_f32 from local downloads only.

For each pinned half-trading-day FPPMW member (chronological: trading day,
then h1 = 04:00:04..16:00:00, h2 = 16:00:04..04:00:00 NEM time):
  * stream-inflate the nested zip layers (scripts/fpp_stream.py),
  * key columns on the I,FPP,UNIT_MW header,
  * keep D,FPP,UNIT_MW rows whose FPP_UNITID is a pinned BESS DUID,
  * place each row in its 4-second slot (10,800 slots per half-day),
  * per (DUID, file): drop the trace if any slot is missing, MEASURED_MW is
    blank/non-finite, a duplicate slot conflicts, MW_QUALITY_FLAG is not
    1 (good) or 2 (suspect), or one stored float32 value fills >= 80 % of the
    slots (idle / held all half-day),
  * concatenate the surviving traces in sorted-DUID order as little-endian
    float32 (float(text) rounded to nearest binary32) -> one sample per file.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import derive_bess  # noqa: E402
import fpp_stream  # noqa: E402

DATASET_ID = "aemo_nem_fpp_bess_4s_measured_mw_f32"
SERIES_ID = "bess_measured_mw_f32"
SLOTS = 10800
STEP = 4
DOMINANT_MAX = 0.80
GOOD_FLAGS = {b"1", b"2"}


def read_members(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "scripts", "members.tsv")) as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            rows.append(dict(file_date=f[0], half=f[1], weekly=f[2], member=f[4],
                             range_len=int(f[6]), crc=int(f[7], 16), inner_size=int(f[8])))
    return rows


def read_bess(recipe_dir):
    with open(os.path.join(recipe_dir, "scripts", "bess_duids.txt")) as fh:
        return [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]


def window_start(file_date, half):
    day = dt.datetime.strptime(file_date, "%Y%m%d") - dt.timedelta(days=1)
    return day + dt.timedelta(hours=4 if half == "h1" else 16, seconds=STEP)


def process_member(path, m, bess_set):
    w0 = window_start(m["file_date"], m["half"])
    hdr = None
    ncol = iu = it = iv = im = iq = -1
    vals: dict[bytes, list] = {}
    flags: dict[bytes, list] = {}
    vers: dict[bytes, list] = {}
    conflicts = collections.Counter()
    out_of_window = 0
    d_rows = 0
    last_ts = None
    last_slot = None
    info: dict = {}
    chunks = fpp_stream.iter_csv_chunks(path, m["member"], m["crc"], m["inner_size"], info)
    for line in fpp_stream.iter_lines(chunks):
        if line.startswith(b"D,"):
            d_rows += 1
            f = line.split(b",")
            if len(f) != ncol or f[1] != b"FPP" or f[2] != b"UNIT_MW":
                raise SystemExit(f"{m['member']}: malformed D row {line[:160]!r}")
            unit = f[iu]
            if unit not in bess_set:
                continue
            ts = f[it]
            if ts != last_ts:
                t = dt.datetime.strptime(ts.strip(b'"').decode(), "%Y/%m/%d %H:%M:%S")
                sec = (t - w0).total_seconds()
                last_ts = ts
                last_slot = int(sec // STEP) if sec % STEP == 0 and 0 <= sec < SLOTS * STEP else None
            if last_slot is None:
                out_of_window += 1
                continue
            if unit not in vals:
                vals[unit] = [None] * SLOTS
                flags[unit] = [None] * SLOTS
                vers[unit] = [None] * SLOTS
            s = last_slot
            v = int(f[iv])
            if vals[unit][s] is not None:
                if v < vers[unit][s]:
                    continue
                if v == vers[unit][s]:
                    if (f[im], f[iq]) != (vals[unit][s], flags[unit][s]):
                        conflicts[unit] += 1
                    continue
            vals[unit][s] = f[im]
            flags[unit][s] = f[iq]
            vers[unit][s] = v
        elif line.startswith(b"I,"):
            h = line.decode().split(",")
            if h[1:3] != ["FPP", "UNIT_MW"]:
                raise SystemExit(f"{m['member']}: unexpected I header {line[:120]!r}")
            hdr = {c: k for k, c in enumerate(h)}
            ncol = len(h)
            iu, it, iv, im, iq = (hdr["FPP_UNITID"], hdr["MEASUREMENT_DATETIME"], hdr["VERSIONNO"],
                                  hdr["MEASURED_MW"], hdr["MW_QUALITY_FLAG"])
    if hdr is None:
        raise SystemExit(f"{m['member']}: no I,FPP,UNIT_MW header")
    return vals, flags, conflicts, out_of_window, d_rows, info


def finalize_units(vals, flags, conflicts):
    kept = []  # (duid, bytes, n_good, n_suspect)
    dropped = collections.defaultdict(list)
    for unit in sorted(vals):
        name = unit.decode()
        vv, ff = vals[unit], flags[unit]
        missing = sum(1 for x in vv if x is None)
        if missing:
            dropped["missing_slots"].append(f"{name}:{missing}")
            continue
        if conflicts.get(unit):
            dropped["conflicting_duplicates"].append(name)
            continue
        badf = collections.Counter(x for x in ff if x not in GOOD_FLAGS)
        if badf:
            dropped["bad_or_unused_quality"].append(
                f"{name}:" + ",".join(f"{k.decode()}x{c}" for k, c in sorted(badf.items())))
            continue
        try:
            nums = [float(x) for x in vv]
        except ValueError:
            dropped["non_numeric"].append(name)
            continue
        if not all(math.isfinite(x) for x in nums):
            dropped["non_finite"].append(name)
            continue
        raw = struct.pack(f"<{SLOTS}f", *nums)
        words = collections.Counter(raw[i:i + 4] for i in range(0, len(raw), 4))
        top = words.most_common(1)[0][1]
        if top >= DOMINANT_MAX * SLOTS:
            dropped["dominant_value_ge_80pct"].append(
                f"{name}:{struct.unpack('<f', words.most_common(1)[0][0])[0]:g}")
            continue
        n_good = sum(1 for x in ff if x == b"1")
        kept.append((name, raw, n_good, SLOTS - n_good))
    return kept, dict(dropped)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    data = a.data_root
    dl = os.path.join(data, "downloads", DATASET_ID)
    reg = os.path.join(dl, "registration")
    out_dir = os.path.join(data, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data, "index", DATASET_ID)
    filt_dir = os.path.join(data, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith(".bin"):
            os.remove(os.path.join(out_dir, fn))

    bess = read_bess(a.recipe_dir)
    derived, _rej = derive_bess.derive(
        os.path.join(reg, "PUBLIC_ARCHIVE_DUDETAILSUMMARY_FILE01_202611010000.zip"),
        os.path.join(reg, "PUBLIC_ARCHIVE_DUALLOC_FILE01_202611010000.zip"),
        os.path.join(reg, "PUBLIC_ARCHIVE_GENUNITS_FILE01_202611010000.zip"))
    if derived != bess:
        raise SystemExit("frozen bess_duids.txt differs from the registration-table derivation")
    bess_set = {d.encode() for d in bess}

    members = read_members(a.recipe_dir)
    members.sort(key=lambda m: (m["file_date"], m["half"]))
    index_rows, stats = [], []
    for m in members:
        path = os.path.join(dl, "members", m["member"][:-4] + ".zipentry")
        if not os.path.isfile(path):
            raise SystemExit(f"missing local member {path}; run download.sh")
        vals, flags, conflicts, oow, d_rows, info = process_member(path, m, bess_set)
        kept, dropped = finalize_units(vals, flags, conflicts)
        trading_day = (dt.datetime.strptime(m["file_date"], "%Y%m%d") - dt.timedelta(days=1)).strftime("%Y%m%d")
        w0 = window_start(m["file_date"], m["half"])
        st = dict(file_date=m["file_date"], half=m["half"], trading_day=trading_day, member=m["member"],
                  csv_member=info.get("csv_member"), csv_bytes=info.get("csv_size"), d_rows=d_rows,
                  bess_units_present=len(vals), bess_units_absent=sorted(set(bess) - {u.decode() for u in vals}),
                  units_kept=len(kept), dropped=dropped, out_of_window_rows=oow)
        stats.append(st)
        print(f"{trading_day} {m['half']}: present={len(vals)} kept={len(kept)} "
              f"dropped={ {k: len(v) for k, v in dropped.items()} } oow={oow}", flush=True)
        if not kept:
            continue
        payload = b"".join(k[1] for k in kept)
        fname = f"{trading_day}_{m['half']}.bin"
        with open(os.path.join(out_dir, fname), "wb") as fh:
            fh.write(payload)
        n = len(payload) // 4
        arr = struct.unpack(f"<{n}f", payload)
        zero = sum(1 for x in arr if x == 0.0)
        index_rows.append(dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID,
            sample_path=os.path.relpath(os.path.join(out_dir, fname), data),
            numeric_kind="float", bit_width=32, float_format="ieee754", endianness="little",
            element_size_bytes=4, sample_size_bytes=len(payload), value_count=n,
            trading_day=trading_day, half=m["half"],
            window_start=w0.strftime("%Y-%m-%dT%H:%M:%S+10:00"),
            window_end=(w0 + dt.timedelta(seconds=STEP * (SLOTS - 1))).strftime("%Y-%m-%dT%H:%M:%S+10:00"),
            source_member=m["member"], source_weekly_zip=m["weekly"], csv_member=info.get("csv_member"),
            values_per_unit=SLOTS, unit_count=len(kept), units=[k[0] for k in kept],
            quality_good_count=sum(k[2] for k in kept), quality_suspect_count=sum(k[3] for k in kept),
            zero_fraction=round(zero / n, 6), min=min(arr), max=max(arr),
            sha256=hashlib.sha256(payload).hexdigest()))
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    tot_v = sum(r["value_count"] for r in index_rows)
    summary = dict(samples=len(index_rows), values=tot_v, bytes=4 * tot_v,
                   unit_traces=sum(r["unit_count"] for r in index_rows), files=stats)
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(f"samples={len(index_rows)} values={tot_v} bytes={4 * tot_v} unit_traces={summary['unit_traces']}")
    if not index_rows:
        raise SystemExit("no samples produced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
