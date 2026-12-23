#!/usr/bin/env python3
"""ds004696 (HAPwave, Mayo Clinic CCEP SEEG) recipe tool.

Commands:
  selftest                      synthetic RED encode/decode + CRC self-test
  check-description --path P    CC0 license / name / DOI check
  check-file --kind K --path P  semantic check of one downloaded file
  build --recipe-dir --data-dir decode every selected channel to int32 LE
"""
import argparse
import csv
import hashlib
import json
import os
import random
import struct
import sys
import time
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mef3_red as mef  # noqa: E402
import discover as disc  # noqa: E402

DATASET_ID = "openneuro_ds004696_mayo_ccep_seeg_mef3_counts_i32"
SERIES_ID = "seeg_ccep_adc_counts_i32"
RAIL = 131071  # discrete out-of-range (saturation/overflow) code; real signal stays within +/-37,026
OVERFLOW_CODE = RAIL
INT16_MAX = 32767
MAX_MODE_FRACTION = 0.5
MIN_DISTINCT = 1000


class RecipeError(SystemExit):
    pass


def log(msg):
    print(f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] {msg}", flush=True)


# --------------------------------------------------------------------------


def selftest():
    rnd = random.Random(20261223)
    cases = [[7] * 2048, [0], [-2147483648, 2147483647, 0, -128, 127, -127, 128, -129],
             [RAIL] * 40 + [-RAIL] * 40 + list(range(-300, 300, 3))]
    for _ in range(120):
        n = rnd.choice([1, 2, 5, 64, 2048, 2067, 10240])
        v = rnd.randint(-RAIL, RAIL)
        mode = rnd.random()
        vals = []
        for _ in range(n):
            if mode < 0.3:
                v += rnd.randint(-6, 6)
            elif mode < 0.6:
                v += int(rnd.gauss(0, 70))
            elif mode < 0.8:
                v = rnd.randint(-2 ** 31, 2 ** 31 - 1)
            else:
                v += rnd.choice([0, 0, 1, -1, 127, -127, 128, -128, 4000, -4000])
            v = max(-2 ** 31, min(2 ** 31 - 1, v))
            vals.append(v)
        cases.append(vals)
    for vals in cases:
        blk = mef.encode_red_block(vals, start_time=rnd.randint(0, 2 ** 40))
        out, hdr = mef.decode_red_block(blk)
        if list(out) != vals:
            raise RecipeError("selftest: RED round trip failed")
        # A flipped payload byte must be caught by the block CRC.
        bad = bytearray(blk)
        bad[mef.RED_BLOCK_HEADER_BYTES] ^= 0x01
        try:
            mef.decode_red_block(bytes(bad))
        except mef.Mef3Error:
            pass
        else:
            raise RecipeError("selftest: corrupted block not rejected")
    # Lossy / encrypted / detrended headers must be rejected.
    blk = bytearray(mef.encode_red_block(list(range(100))))
    for mutate in ("scale", "enc", "detrend"):
        b = bytearray(blk)
        if mutate == "scale":
            struct.pack_into("<f", b, 24, 2.0)
        elif mutate == "enc":
            b[4] |= 2
        else:
            struct.pack_into("<f", b, 16, 0.5)
        struct.pack_into("<I", b, 0, mef.crc_calculate(b[4:]))
        try:
            mef.decode_red_block(bytes(b))
        except mef.Mef3Error:
            continue
        raise RecipeError(f"selftest: {mutate} block not rejected")
    log(f"selftest ok: {len(cases)} synthetic RED blocks round-trip; CRC/lossy/encrypted guards work")


def check_description(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if d.get("License") != "CC0":
        raise RecipeError(f"License {d.get('License')!r} != 'CC0'")
    if d.get("Name") != "HAPwave_bids":
        raise RecipeError(f"Name {d.get('Name')!r}")
    if d.get("DatasetDOI") != "doi:10.18112/openneuro.ds004696.v1.0.1":
        raise RecipeError(f"DatasetDOI {d.get('DatasetDOI')!r}")
    log("dataset_description ok: License=CC0, Name=HAPwave_bids, DOI 10.18112/openneuro.ds004696.v1.0.1")


def check_file(kind, path, subject=None, channel=None):
    buf = Path(path).read_bytes()
    if kind == "tmet":
        m = disc.tmet_check(buf, path)
        if channel and m["channel_name"] != channel:
            raise RecipeError(f"{path}: channel name {m['channel_name']!r}")
        if m["code_extreme_abs"] <= INT16_MAX:
            raise RecipeError(f"{path}: native range within int16 (selection rule violated)")
    elif kind == "tidx":
        uh, entries = mef.parse_tidx(buf)
        if channel and uh["channel_name"] != channel:
            raise RecipeError(f"{path}: channel name {uh['channel_name']!r}")
        if not entries:
            raise RecipeError(f"{path}: no index entries")
    elif kind == "tdat":
        uh = mef.parse_universal_header(buf, "tdat")
        if channel and uh["channel_name"] != channel:
            raise RecipeError(f"{path}: channel name {uh['channel_name']!r}")
        hdr = mef.parse_block_header(buf, mef.UNIVERSAL_HEADER_BYTES)
        if hdr["flags"] & mef.RED_ENCRYPTION_MASKS or hdr["scale_factor"] != 1.0:
            raise RecipeError(f"{path}: first RED block encrypted or lossy")
    elif kind == "channels_tsv":
        names = disc.seeg_good(path)
        if channel and channel not in names:
            raise RecipeError(f"{path}: {channel} is not SEEG/good")
    elif kind == "dataset_description":
        check_description(path)
    else:
        raise RecipeError(f"unknown kind {kind}")


# --------------------------------------------------------------------------


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_tables(recipe_dir):
    sel = disc.read_selection(Path(recipe_dir) / "selection.tsv")
    files = list(csv.DictReader(open(Path(recipe_dir) / "files.tsv", encoding="utf-8"), delimiter="\t"))
    if not files or list(files[0].keys()) != disc.FILES_HEADER:
        raise RecipeError("files.tsv: bad header")
    return sel, files


def local_path(data_dir, key):
    return Path(data_dir) / "downloads" / DATASET_ID / key[len("ds004696/"):]


def series_stats(a):
    n = len(a)
    cnt = Counter(a)
    mode_val, mode_n = cnt.most_common(1)[0]
    beyond = sum(c for v, c in cnt.items() if v > INT16_MAX or v < -INT16_MAX)
    beyond_signal = sum(c for v, c in cnt.items() if v != OVERFLOW_CODE and (v > INT16_MAX or v < -INT16_MAX))
    non_overflow = [v for v in cnt if v != OVERFLOW_CODE]
    stray = [v for v in non_overflow if abs(v) > 65535]
    if stray:
        raise RecipeError(f"value(s) {sorted(stray)[:5]} beyond 17 bits other than the overflow code {OVERFLOW_CODE}")
    longest = 1
    run = 1
    prev = a[0]
    for v in a[1:]:
        if v == prev:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1
            prev = v
    s = sum(a)
    mean = s / n
    var = sum(c * (v - mean) ** 2 for v, c in cnt.items()) / n
    return {
        "min": min(cnt),
        "max": max(cnt),
        "distinct_values": len(cnt),
        "mode_value": mode_val,
        "mode_fraction": mode_n / n,
        "values_beyond_int16": beyond,
        "values_at_overflow_code": cnt.get(OVERFLOW_CODE, 0),
        "values_beyond_int16_excluding_overflow_code": beyond_signal,
        "max_abs_non_overflow": max(abs(v) for v in non_overflow),
        "values_at_pos_rail": cnt.get(RAIL, 0),
        "values_at_neg_rail": cnt.get(-RAIL, 0),
        "longest_constant_run": longest,
        "mean": mean,
        "std": var ** 0.5,
    }


def check_degenerate(label, st):
    if st["min"] == st["max"]:
        raise RecipeError(f"{label}: constant series")
    if st["distinct_values"] < MIN_DISTINCT:
        raise RecipeError(f"{label}: only {st['distinct_values']} distinct values")
    if st["mode_fraction"] > MAX_MODE_FRACTION:
        raise RecipeError(f"{label}: one value fills {st['mode_fraction']:.1%}")
    if st["std"] < 10:
        raise RecipeError(f"{label}: std {st['std']:.2f} counts (flat channel)")


def build(recipe_dir, data_dir):
    if sys.byteorder != "little":
        raise RecipeError("little-endian host required (array.tofile writes native order)")
    sel, files = load_tables(recipe_dir)
    by_key = {}
    for f in files:
        p = local_path(data_dir, f["key"])
        if not p.is_file() or p.stat().st_size != int(f["size_bytes"]):
            raise RecipeError(f"missing or wrong-size local file {p}")
        if md5_file(p) != f["md5"]:
            raise RecipeError(f"MD5 mismatch {p}")
        by_key[(f["kind"], f["subject"], f["channel"])] = p
    check_description(by_key[("dataset_description", "-", "-")])

    out_dir = Path(data_dir) / "samples" / DATASET_ID / SERIES_ID
    idx_dir = Path(data_dir) / "index" / DATASET_ID
    filt_dir = Path(data_dir) / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    rows = []
    hashes = {}
    tot_values = tot_beyond = tot_pos = tot_neg = 0
    tot_overflow = tot_beyond_signal = 0
    max_abs_signal = 0
    for r in sel:
        subj, ch = r["subject"], r["channel"]
        label = f"{subj} {ch}"
        t0 = time.time()
        names = disc.seeg_good(by_key[("channels_tsv", subj, "-")])
        if ch not in names:
            raise RecipeError(f"{label}: not SEEG/good in channels.tsv")
        tmet = by_key[("tmet", subj, ch)].read_bytes()
        m = disc.tmet_check(tmet, label)
        if m["code_extreme_abs"] <= INT16_MAX:
            raise RecipeError(f"{label}: tmet range within int16")
        samples, info = mef.decode_channel(by_key[("tdat", subj, ch)].read_bytes(),
                                           by_key[("tidx", subj, ch)].read_bytes(), tmet)
        if info["meta"]["channel_name"] != ch:
            raise RecipeError(f"{label}: channel name mismatch")
        n = len(samples)
        if n != int(r["number_of_samples"]) or info["number_of_blocks"] != int(r["number_of_blocks"]):
            raise RecipeError(f"{label}: sample/block count differs from selection.tsv")
        tmax, tmin = int(r["tmet_native_max_code"]), int(r["tmet_native_min_code"])
        expect = {"inverted": (-tmax, -tmin), "direct": (tmin, tmax)}[info["tmet_native_polarity"]]
        if (info["min"], info["max"]) != expect:
            raise RecipeError(f"{label}: decoded range differs from selection.tsv")
        st = series_stats(samples)
        check_degenerate(label, st)
        raw = samples.tobytes()
        sha = hashlib.sha256(raw).hexdigest()
        if sha in hashes:
            raise RecipeError(f"{label}: duplicate payload of {hashes[sha]}")
        hashes[sha] = label
        name = f"{subj}_ses-ieeg01_task-ccep_run-01_{ch}.bin"
        tmp = out_dir / (name + ".tmp")
        tmp.write_bytes(raw)
        tmp.rename(out_dir / name)
        tot_values += n
        tot_beyond += st["values_beyond_int16"]
        tot_pos += st["values_at_pos_rail"]
        tot_neg += st["values_at_neg_rail"]
        tot_overflow += st["values_at_overflow_code"]
        tot_beyond_signal += st["values_beyond_int16_excluding_overflow_code"]
        max_abs_signal = max(max_abs_signal, st["max_abs_non_overflow"])
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "subject": subj,
            "channel": ch,
            "sampling_rate_hz": 2048.0,
            "units_conversion_factor_uv_per_count": disc.EXPECTED_UCF,
            "duration_s": n / 2048.0,
            "number_of_blocks": info["number_of_blocks"],
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct_values"],
            "mode_fraction": round(st["mode_fraction"], 6),
            "values_beyond_int16": st["values_beyond_int16"],
            "values_at_overflow_code": st["values_at_overflow_code"],
            "values_beyond_int16_excluding_overflow_code": st["values_beyond_int16_excluding_overflow_code"],
            "max_abs_non_overflow": st["max_abs_non_overflow"],
            "values_at_pos_rail": st["values_at_pos_rail"],
            "values_at_neg_rail": st["values_at_neg_rail"],
            "longest_constant_run": st["longest_constant_run"],
            "mean": round(st["mean"], 3),
            "std": round(st["std"], 3),
            "tdat_body_crc_matches": info["tdat_body_crc_matches"],
            "tmet_native_polarity": info["tmet_native_polarity"],
            "sha256": sha,
        })
        log(f"{label}: {n} samples, {info['number_of_blocks']} blocks, range {st['min']}..{st['max']}, "
            f"std {st['std']:.1f}, beyond int16 {st['values_beyond_int16']} "
            f"(overflow code {st['values_at_overflow_code']}, signal {st['values_beyond_int16_excluding_overflow_code']}, "
            f"max|signal| {st['max_abs_non_overflow']}), "
            f"polarity {info['tmet_native_polarity']}, body_crc {info['tdat_body_crc_matches']}, "
            f"{time.time() - t0:.1f}s")

    with open(idx_dir / "samples.jsonl.tmp", "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=False) + "\n")
    os.replace(idx_dir / "samples.jsonl.tmp", idx_dir / "samples.jsonl")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": tot_values,
        "total_size_bytes": tot_values * 4,
        "values_beyond_int16": tot_beyond,
        "fraction_beyond_int16": tot_beyond / tot_values,
        "values_at_overflow_code": tot_overflow,
        "overflow_code": OVERFLOW_CODE,
        "channels_with_overflow_code": sum(1 for r in rows if r["values_at_overflow_code"] > 0),
        "values_beyond_int16_excluding_overflow_code": tot_beyond_signal,
        "fraction_beyond_int16_excluding_overflow_code": tot_beyond_signal / tot_values,
        "channels_with_signal_beyond_int16": sum(1 for r in rows if r["values_beyond_int16_excluding_overflow_code"] > 0),
        "max_abs_non_overflow": max_abs_signal,
        "values_at_pos_rail": tot_pos,
        "values_at_neg_rail": tot_neg,
        "subjects": sorted({r["subject"] for r in rows}),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    log(f"build summary: {json.dumps(summary)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-description"); p.add_argument("--path", required=True)
    p = sub.add_parser("check-file")
    p.add_argument("--kind", required=True); p.add_argument("--path", required=True)
    p.add_argument("--subject"); p.add_argument("--channel")
    p = sub.add_parser("build"); p.add_argument("--recipe-dir", required=True); p.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "selftest":
            selftest()
        elif a.cmd == "check-description":
            check_description(a.path)
        elif a.cmd == "check-file":
            ch = a.channel if a.channel and a.channel != "-" else None
            check_file(a.kind, a.path, a.subject, ch)
        elif a.cmd == "build":
            build(a.recipe_dir, a.data_dir)
    except mef.Mef3Error as exc:
        raise RecipeError(f"MEF3 error: {exc}")


if __name__ == "__main__":
    main()
