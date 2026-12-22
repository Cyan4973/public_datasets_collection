#!/usr/bin/env python3
"""LRO LEND science EDR (LRO-L-LEND-2-EDR-V1.0) STN1 spectrum decoder.

Pure standard library. Subcommands:
  self-test                       synthetic round-trip of the row decoder
  check-fmt   --fmt F             STN1_SPECTRUM layout from LEND_EDR_SCI.FMT
  check-label --label L --day D   PDS3 label fields
  check-dat   --dat F --day D     size, sync on every row (download validation)
  build       --sources S --fmt F --download-dir D --data-root R --dataset-id I

Row layout (LEND_EDR_SCI.FMT): 370-byte fixed-length binary rows, one per
second; SYNCRO_SEQUENCE 7C6EA12C at byte 1, LRO_TIME_SEC (MSB uint32) at byte
13, STN1_SPECTRUM = 16 x MSB_UNSIGNED_INTEGER(2) at START_BYTE 19 (offset 18).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
from pathlib import Path

ROW_BYTES = 370
ROWS = 86400
FILE_BYTES = ROW_BYTES * ROWS
SYNC = bytes.fromhex("7c6ea12c")
STN1_OFFSET = 18
CHANNELS = 16
TIME_OFFSET = 12
SERIES_ID = "stn1_spectrum_counts_u8"
# A day is excluded (not fatal) when more than this many 1 s rows have an
# all-zero STN1 spectrum: at the lowest observed live rate (~15 counts/s)
# P(sum == 0) ~ 3e-7 per row, so zero-sum rows mean the detector was off.
MAX_ZERO_SUM_ROWS = 300
# A day is excluded (not fatal) when any UTC hour's mean STN1 rate exceeds
# this multiple of the day's median hourly rate: a solar-energetic-particle
# onset (proton-dominated regime). Quiet days stay <= 1.13 (orbital altitude
# modulation); 2013-05-15 reaches 2.37 after the X1.2 flare of that day.
MAX_HOUR_RATE_RATIO = 1.5
# A day is excluded (not fatal) when any UTC hour's mean STN1 channel-1 count
# exceeds this value: an alternate STN1 instrument setting (2010-01-15
# 00:00-15:47 UTC: hourly ch1 4.6-5.9 and ch2 4.8-5.9 counts/s, ending at
# the source's PARAMETERS_CHANGED rows 56843-58847), against hourly ch1
# <= 0.04 on normal days.
MAX_HOUR_CH1_MEAN = 0.5
PARAMS_CHANGED_OFFSET = 17  # PARAMETERS_CHANGED, START_BYTE 18, 1 byte

STN1 = struct.Struct(">16H")
TIME = struct.Struct(">I")


def decode_rows(buf: bytes, rows: int):
    """Yield (lro_time_sec, 16-tuple of STN1 counts) per row; checks sync."""
    for i in range(rows):
        base = i * ROW_BYTES
        if buf[base:base + 4] != SYNC:
            raise ValueError(f"row {i}: bad sync {buf[base:base + 4].hex()}")
        yield TIME.unpack_from(buf, base + TIME_OFFSET)[0], STN1.unpack_from(buf, base + STN1_OFFSET)


def parse_fmt(text: str) -> list[dict]:
    cols = []
    for block in re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT\s*=\s*COLUMN", text, flags=re.S):
        d = {}
        for key in ("NAME", "START_BYTE", "BYTES", "ITEMS", "ITEM_BYTES", "DATA_TYPE", "COLUMN_NUMBER"):
            m = re.search(rf"^\s*{key}\s*=\s*(\S+)", block, flags=re.M)
            if m:
                d[key] = m.group(1)
        cols.append(d)
    return cols


def check_fmt(path: Path) -> None:
    cols = parse_fmt(path.read_text(encoding="latin-1"))
    by = {c.get("NAME"): c for c in cols}
    s = by.get("STN1_SPECTRUM")
    if not s or (s.get("START_BYTE"), s.get("BYTES"), s.get("ITEMS"), s.get("ITEM_BYTES"), s.get("DATA_TYPE")) != (
        str(STN1_OFFSET + 1), "32", str(CHANNELS), "2", "MSB_UNSIGNED_INTEGER"):
        raise SystemExit(f"FATAL: STN1_SPECTRUM layout differs from expectation: {s}")
    sy = by.get("SYNCRO_SEQUENCE", {})
    t = by.get("LRO_TIME_SEC", {})
    if sy.get("START_BYTE") != "1" or t.get("START_BYTE") != str(TIME_OFFSET + 1) or t.get("BYTES") != "4":
        raise SystemExit("FATAL: SYNCRO_SEQUENCE / LRO_TIME_SEC layout differs")
    last = max(int(c["START_BYTE"]) + int(c["BYTES"]) - 1 for c in cols)
    if len(cols) != 18 or last != ROW_BYTES:
        raise SystemExit(f"FATAL: expected 18 columns ending at byte {ROW_BYTES}, got {len(cols)} ending at {last}")
    print(f"fmt ok: STN1_SPECTRUM START_BYTE={s['START_BYTE']} ITEMS={s['ITEMS']} ITEM_BYTES={s['ITEM_BYTES']} MSB")


def check_label(path: Path, day: str) -> None:
    text = path.read_text(encoding="latin-1")
    want = {
        "RECORD_TYPE": "FIXED_LENGTH",
        "RECORD_BYTES": str(ROW_BYTES),
        "FILE_RECORDS": str(ROWS),
        "ROW_BYTES": str(ROW_BYTES),
        "ROWS": str(ROWS),
        "COLUMNS": "18",
        "INTERCHANGE_FORMAT": "BINARY",
        "DATA_SET_ID": '"LRO-L-LEND-2-EDR-V1.0"',
        "PRODUCT_TYPE": '"LEND_EDR_SCI"',
        "^STRUCTURE": '"LEND_EDR_SCI.FMT"',
        "PRODUCT_ID": f'"LEND_EDR_SCI_{day}_DAT"',
    }
    for key, val in want.items():
        m = re.search(rf"^\s*{re.escape(key)}\s*=\s*(\S+)", text, flags=re.M)
        if not m or m.group(1) != val:
            raise SystemExit(f"FATAL: label {path.name}: {key} = {m.group(1) if m else None}, expected {val}")
    print(f"label ok: {path.name}")


def check_dat(path: Path) -> None:
    size = path.stat().st_size
    if size != FILE_BYTES:
        raise SystemExit(f"FATAL: {path.name} is {size} bytes, expected {FILE_BYTES}")
    buf = path.read_bytes()
    bad = sum(1 for i in range(ROWS) if buf[i * ROW_BYTES:i * ROW_BYTES + 4] != SYNC)
    if bad:
        raise SystemExit(f"FATAL: {path.name}: {bad} rows without sync 7C6EA12C")
    print(f"dat ok: {path.name} rows={ROWS} sync=all")


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, l.split("\t"))) for l in lines[1:] if l.strip()]


def decode_day(dat: Path) -> tuple[bytes, dict]:
    buf = dat.read_bytes()
    if len(buf) != FILE_BYTES:
        raise SystemExit(f"FATAL: {dat} size {len(buf)}")
    out = bytearray(ROWS * CHANNELS)
    ch_sum = [0] * CHANNELS
    hist = [0] * 256
    zero_rows = 0
    time_steps_bad = 0
    params_changed = sum(1 for i in range(ROWS) if buf[i * ROW_BYTES + PARAMS_CHANGED_OFFSET])
    prev_t = None
    t0 = None
    pos = 0
    for t, v in decode_rows(buf, ROWS):
        if max(v) > 255:
            raise SystemExit(f"FATAL: {dat.name}: STN1 value {max(v)} > 255 at row {pos // CHANNELS}")
        out[pos:pos + CHANNELS] = bytes(v)
        pos += CHANNELS
        if t0 is None:
            t0 = t
        if prev_t is not None and t - prev_t != 1:
            time_steps_bad += 1
        prev_t = t
        if not any(v):
            zero_rows += 1
        for k in range(CHANNELS):
            ch_sum[k] += v[k]
            hist[v[k]] += 1
    hours = sorted(sum(out[h * 3600 * CHANNELS:(h + 1) * 3600 * CHANNELS]) for h in range(24))
    hour_ratio = hours[-1] / ((hours[11] + hours[12]) / 2) if (hours[11] + hours[12]) else float("inf")
    hour_ch1 = max(sum(out[h * 3600 * CHANNELS + 1:(h + 1) * 3600 * CHANNELS:CHANNELS]) for h in range(24)) / 3600
    vmax = max(i for i, c in enumerate(hist) if c)
    vmin = min(i for i, c in enumerate(hist) if c)
    stats = {
        "rows": ROWS,
        "min": vmin,
        "max": vmax,
        "zero_share": round(hist[0] / (ROWS * CHANNELS), 6),
        "distinct_values": sum(1 for c in hist if c),
        "zero_sum_rows": zero_rows,
        "mean_counts_per_second": round(sum(ch_sum) / ROWS, 4),
        "channel_means": [round(s / ROWS, 4) for s in ch_sum],
        "lro_time_sec_first": t0,
        "lro_time_sec_last": prev_t,
        "time_step_anomalies": time_steps_bad,
        "max_hour_rate_ratio": round(hour_ratio, 4),
        "max_hour_ch1_mean": round(hour_ch1, 4),
        "parameters_changed_rows": params_changed,
    }
    return bytes(out), stats


def build(args) -> None:
    root = Path(args.data_root)
    did = args.dataset_id
    srcs = read_sources(Path(args.sources))
    sample_dir = root / "samples" / did / SERIES_ID
    index_dir = root / "index" / did
    sample_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    rows_out = []
    excluded = []
    for s in srcs:
        day = s["day"]
        dat = Path(args.download_dir) / s["rel_dir"] / f"lend_edr_sci_{day}.dat"
        payload, st = decode_day(dat)
        if st["zero_sum_rows"] > MAX_ZERO_SUM_ROWS:
            excluded.append({"day": day, "reason": f"zero_sum_rows {st['zero_sum_rows']} > {MAX_ZERO_SUM_ROWS} (detector off)", **st})
            print(f"exclude {day}: zero_sum_rows={st['zero_sum_rows']}")
            continue
        if st["max_hour_ch1_mean"] > MAX_HOUR_CH1_MEAN:
            excluded.append({"day": day, "reason": f"max_hour_ch1_mean {st['max_hour_ch1_mean']} > {MAX_HOUR_CH1_MEAN} (alternate STN1 instrument setting)", **st})
            print(f"exclude {day}: max_hour_ch1_mean={st['max_hour_ch1_mean']} parameters_changed_rows={st['parameters_changed_rows']}")
            continue
        if st["max_hour_rate_ratio"] > MAX_HOUR_RATE_RATIO:
            excluded.append({"day": day, "reason": f"max_hour_rate_ratio {st['max_hour_rate_ratio']} > {MAX_HOUR_RATE_RATIO} (solar particle event)", **st})
            print(f"exclude {day}: max_hour_rate_ratio={st['max_hour_rate_ratio']} max={st['max']}")
            continue
        rel = f"samples/{did}/{SERIES_ID}/lend_stn1_{day}.u8"
        tmp = root / (rel + ".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, root / rel)
        row = {
            "dataset_id": did,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(payload),
            "shape": [ROWS, CHANNELS],
            "axes": ["second", "stn1_channel"],
            "day": day,
            "source_file": f"data/{s['rel_dir']}/lend_edr_sci_{day}.dat",
            "source_md5": s["md5"],
            "sha256": hashlib.sha256(payload).hexdigest(),
            **st,
        }
        rows_out.append(row)
        print(f"sample {day}: max={st['max']} zero_share={st['zero_share']} rate={st['mean_counts_per_second']} "
              f"zero_sum_rows={st['zero_sum_rows']} time_anom={st['time_step_anomalies']} hour_ratio={st['max_hour_rate_ratio']} "
              f"hour_ch1={st['max_hour_ch1_mean']} params_changed={st['parameters_changed_rows']}")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as f:
        for r in rows_out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(index_dir / "excluded_days.jsonl", "w", encoding="utf-8") as f:
        for r in excluded:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows_out)
    gmax = max(r["max"] for r in rows_out)
    zs = sum(r["zero_share"] * r["value_count"] for r in rows_out) / max(1, sum(r["value_count"] for r in rows_out))
    chm = [round(sum(r["channel_means"][k] for r in rows_out) / len(rows_out), 3) for k in range(CHANNELS)]
    print(f"samples={len(rows_out)} excluded={len(excluded)} total_bytes={total} max={gmax} zero_share={zs:.4f}")
    print(f"mean channel profile={chm}")


def self_test() -> None:
    import random
    rng = random.Random(7)
    rows = 50
    buf = bytearray()
    truth = []
    for i in range(rows):
        v = tuple(rng.randrange(0, 256) for _ in range(CHANNELS))
        truth.append((1000 + i, v))
        r = bytearray(rng.randrange(256) for _ in range(ROW_BYTES))
        r[0:4] = SYNC
        r[TIME_OFFSET:TIME_OFFSET + 4] = (1000 + i).to_bytes(4, "big")
        for k, x in enumerate(v):
            r[STN1_OFFSET + 2 * k:STN1_OFFSET + 2 * k + 2] = x.to_bytes(2, "big")
        buf += r
    got = list(decode_rows(bytes(buf), rows))
    assert got == truth, "decode mismatch"
    bad = bytearray(buf)
    bad[ROW_BYTES * 3] ^= 0xFF
    try:
        list(decode_rows(bytes(bad), rows))
        raise AssertionError("bad sync not detected")
    except ValueError:
        pass
    fmt = ""
    for n, (name, sb, nb) in enumerate([("SYNCRO_SEQUENCE", 1, 4), ("X", 5, 8), ("LRO_TIME_SEC", 13, 4), ("Y", 17, 2)]):
        fmt += f"OBJECT = COLUMN\n NAME = {name}\n START_BYTE = {sb}\n BYTES = {nb}\n DATA_TYPE = MSB_UNSIGNED_INTEGER\nEND_OBJECT = COLUMN\n"
    cols = parse_fmt(fmt)
    assert [c["NAME"] for c in cols] == ["SYNCRO_SEQUENCE", "X", "LRO_TIME_SEC", "Y"]
    print("self-test ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    p = sub.add_parser("check-fmt"); p.add_argument("--fmt", required=True)
    p = sub.add_parser("check-label"); p.add_argument("--label", required=True); p.add_argument("--day", required=True)
    p = sub.add_parser("check-dat"); p.add_argument("--dat", required=True)
    p = sub.add_parser("build")
    for a in ("--sources", "--fmt", "--download-dir", "--data-root", "--dataset-id"):
        p.add_argument(a, required=True)
    args = ap.parse_args()
    if args.cmd == "self-test":
        self_test()
    elif args.cmd == "check-fmt":
        check_fmt(Path(args.fmt))
    elif args.cmd == "check-label":
        check_label(Path(args.label), args.day)
    elif args.cmd == "check-dat":
        check_dat(Path(args.dat))
    elif args.cmd == "build":
        check_fmt(Path(args.fmt))
        build(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
