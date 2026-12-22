#!/usr/bin/env python3
"""Independent verification of the LEND STN1 uint8 samples.

Re-derives every sample from the local EDR .dat files by a different route from
the build (byte slicing instead of struct: per row, the 16 big-endian high
bytes at offsets 18,20,..,48 must be zero and the low bytes 19,21,..,49 are the
values), compares byte-for-byte, re-applies the exclusion rule (same
missing-value policy: > 300 all-zero STN1 rows -> day excluded; any UTC hour
with mean rate > 1.5 x the day's median hourly rate -> day excluded as a
solar-particle-event day; any UTC hour with mean channel-1 count > 0.5 ->
day excluded as an alternate instrument setting), cross-checks
excluded_days.jsonl, and checks the
index, manifest totals and degeneracy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from pathlib import Path

ROW = 370
ROWS = 86400
SYNC = b"\x7c\x6e\xa1\x2c"
MAX_ZERO_SUM_ROWS = 300
MAX_HOUR_RATE_RATIO = 1.5  # max hourly mean / median hourly mean (SEP rule)
MAX_HOUR_CH1_MEAN = 0.5  # max hourly mean channel-1 count (instrument-setting rule)
SERIES = "stn1_spectrum_counts_u8"


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def rederive(dat: Path) -> tuple[bytes, int, int]:
    buf = dat.read_bytes()
    if len(buf) != ROW * ROWS:
        fail(f"{dat} size {len(buf)}")
    out = bytearray()
    zero_rows = 0
    params_changed = 0
    for i in range(ROWS):
        r = buf[i * ROW:(i + 1) * ROW]
        if r[:4] != SYNC:
            fail(f"{dat.name} row {i} sync")
        if any(r[18:50:2]):
            fail(f"{dat.name} row {i}: STN1 value above 255 (non-zero high byte)")
        if r[17]:
            params_changed += 1
        lo = r[19:50:2]
        if not any(lo):
            zero_rows += 1
        out += lo
    return bytes(out), zero_rows, params_changed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--dataset-id", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    root = Path(a.data_root)
    did = a.dataset_id
    man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    lines = (recipe / "sources.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    srcs = [dict(zip(head, l.split("\t"))) for l in lines[1:] if l.strip()]
    idx_path = root / "index" / did / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_day = {r["day"]: r for r in rows}
    if len(by_day) != len(rows):
        fail("duplicate day in index")

    ex_path = root / "index" / did / "excluded_days.jsonl"
    ex_rows = {e["day"]: e for e in (json.loads(l) for l in ex_path.read_text(encoding="utf-8").splitlines() if l.strip())}
    seen_ex = set()

    def check_excluded(day: str, key: str, value, pchg: int) -> None:
        e = ex_rows.get(day)
        if e is None:
            fail(f"{day} excluded by re-derivation ({key}) but missing from excluded_days.jsonl")
        if e.get(key) != value or e.get("parameters_changed_rows") != pchg or key not in e.get("reason", ""):
            fail(f"{day} excluded_days.jsonl entry disagrees: {key}={e.get(key)} expected {value}, "
                 f"parameters_changed_rows={e.get('parameters_changed_rows')} expected {pchg}")
        seen_ex.add(day)

    kept = 0
    excluded = 0
    total = 0
    hist_all = [0] * 256
    for s in srcs:
        day = s["day"]
        dat = root / "downloads" / did / s["rel_dir"] / f"lend_edr_sci_{day}.dat"
        payload, zero_rows, pchg = rederive(dat)
        if zero_rows > MAX_ZERO_SUM_ROWS:
            if day in by_day:
                fail(f"{day} has {zero_rows} zero-sum rows but is in the index")
            check_excluded(day, "zero_sum_rows", zero_rows, pchg)
            excluded += 1
            print(f"excluded {day}: zero_sum_rows={zero_rows}")
            continue
        ch1_hours = [sum(payload[h * 57600 + 1:(h + 1) * 57600:16]) for h in range(24)]
        hour_ch1 = round(max(ch1_hours) / 3600, 4)
        if max(ch1_hours) / 3600 > MAX_HOUR_CH1_MEAN:
            if day in by_day:
                fail(f"{day} has hourly ch1 mean {hour_ch1} (alternate setting) but is in the index")
            check_excluded(day, "max_hour_ch1_mean", hour_ch1, pchg)
            excluded += 1
            print(f"excluded {day}: max_hour_ch1_mean={hour_ch1} parameters_changed_rows={pchg}")
            continue
        hours = []
        for h in range(24):
            seg = payload[h * 57600:(h + 1) * 57600]
            hours.append(sum(seg))
        hours.sort()
        med = (hours[11] + hours[12]) / 2
        ratio = hours[-1] / med if med else float("inf")
        if ratio > MAX_HOUR_RATE_RATIO:
            if day in by_day:
                fail(f"{day} has hourly rate ratio {ratio:.3f} (SEP) but is in the index")
            check_excluded(day, "max_hour_rate_ratio", round(ratio, 4), pchg)
            excluded += 1
            print(f"excluded {day}: max_hour_rate_ratio={ratio:.4f}")
            continue
        r = by_day.get(day)
        if r is None:
            fail(f"{day} missing from index")
        rel = f"samples/{did}/{SERIES}/lend_stn1_{day}.u8"
        if r["sample_path"] != rel:
            fail(f"{day} sample_path {r['sample_path']}")
        got = (root / rel).read_bytes()
        if got != payload:
            fail(f"{day} sample bytes differ from re-derivation")
        expect = {"dataset_id": did, "series_id": SERIES, "numeric_kind": "uint", "bit_width": 8,
                  "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(payload),
                  "value_count": len(payload), "zero_sum_rows": zero_rows,
                  "sha256": hashlib.sha256(payload).hexdigest(), "source_md5": s["md5"],
                  "max_hour_rate_ratio": round(ratio, 4), "max_hour_ch1_mean": hour_ch1,
                  "parameters_changed_rows": pchg}
        for k, v in expect.items():
            if r.get(k) != v:
                fail(f"{day} index {k}={r.get(k)} expected {v}")
        hist = [0] * 256
        for b in payload:
            hist[b] += 1
        if r["max"] != max(i for i, c in enumerate(hist) if c) or r["min"] != min(i for i, c in enumerate(hist) if c):
            fail(f"{day} index min/max mismatch")
        distinct = sum(1 for c in hist if c)
        mode_share = max(hist) / len(payload)
        if distinct < 8 or mode_share > 0.6:
            fail(f"{day} degenerate: distinct={distinct} mode_share={mode_share:.3f}")
        # per-channel liveness: the capture-peak channels 3..14 must all carry counts
        ch = [sum(payload[k::16]) / ROWS for k in range(16)]
        if min(ch[3:15]) < 0.3:
            fail(f"{day} channel profile degenerate: {ch}")
        for i, c in enumerate(hist):
            hist_all[i] += c
        kept += 1
        total += len(payload)
    if seen_ex != set(ex_rows):
        fail(f"excluded_days.jsonl lists days not excluded by re-derivation: {sorted(set(ex_rows) - seen_ex)}")
    if kept != len(rows):
        fail(f"index has {len(rows)} rows, verified {kept}")
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES:
        fail("manifest primary series mismatch")
    if prim[0]["sample_count"] != kept or prim[0]["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {kept}/{total}")
    files = sorted(p.name for p in (root / "samples" / did / SERIES).iterdir())
    if len(files) != kept:
        fail(f"{len(files)} files in sample dir, expected {kept}")
    n = sum(hist_all)
    print(f"verified samples={kept} excluded={excluded} bytes={total} max={max(i for i, c in enumerate(hist_all) if c)} "
          f"zero_share={hist_all[0] / n:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
