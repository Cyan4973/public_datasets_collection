#!/usr/bin/env python3
"""MSL DAN active-mode EDR (DAN_EDR_ACTIV.FMT) decoder and builder.

Pure standard library. Subcommands:
  self-test        decode a synthetic product and check every rule
  check-fmt        check the column layout in DAN_EDR_ACTIV.FMT
  check-downloads  check every pinned label and .dat (size, label fields)
  build            emit one uint8 CTN sample per kept product + index

Row layout (4240-byte rows, 0-based offsets): FRAME_TYPE u8 @90,
PNG_CHARGE_TIME u8 @97, NUM_NORM_PULSES >u16 @122,
ACCUM_TIME >u16 @126 (0.1 s; rows < 100 dropped), PNG_FREQUENCY u8 @128,
LEVELS u8 @129 (240 = both HV low, both discriminators low),
BIN_TIME u8 @130, BIN_SCALING u8 @131, PULSE_TIME >u16 @132, MAX_PULSES >u16 @134,
CTN_SPECTRUM 1024 x >u16 @138 (64 time bins x 16 channels, channel fastest),
CETN_SPECTRUM 1024 x >u16 @2186 (not emitted).
"""
import argparse
import collections
import csv
import hashlib
import json
import os
import re
import struct
import sys
import tempfile

ROW_BYTES = 4240
OFF_FRAME_TYPE = 90
OFF_PNG_CHARGE = 97
OFF_NUM_NORM = 122
OFF_ACCUM = 126
OFF_PNG_FREQ = 128
OFF_LEVELS = 129
OFF_PULSE_TIME = 132
OFF_MAX_PULSES = 134
OFF_BIN_TIME = 130
OFF_BIN_SCALING = 131
OFF_CTN = 138
N_CTN = 1024
ACTIVE_FRAME_TYPE = 2
MIN_ACCUM = 100  # ACCUM_TIME (0.1 s units) below this = trailing stub row, dropped
BINNING = (10, 71)  # (BIN_TIME, BIN_SCALING): the single kept time lattice
LEVELS = 240  # HV1 low, HV2 low, both discriminators low: the single kept detector setting
MIN_NORM_PULSES = 10  # a product needs >= 1 kept row with this many generator pulses
SERIES_ID = "ctn_die_away_counts_u8"

FMT_EXPECT = {
    "FRAME_TYPE": (91, 1, None),
    "ACCUM_TIME": (127, 2, None),
    "NUM_NORM_PULSES": (123, 2, None),
    "PNG_FREQUENCY": (129, 1, None),
    "LEVELS": (130, 1, None),
    "BIN_TIME": (131, 1, None),
    "BIN_SCALING": (132, 1, None),
    "CTN_SPECTRUM": (139, 2048, 1024),
    "CETN_SPECTRUM": (2187, 2048, 1024),
    "FLETCH_CHECKSUM": (4237, 4, None),
}


def parse_label(text):
    """Return dict of top-level and SCIENCE_TABLE keywords (simple PDS3)."""
    out = {}
    obj = None
    for line in text.splitlines():
        m = re.match(r"\s*(\^?[A-Z_:]+)\s*=\s*(.*?)\s*$", line)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip().strip('"')
        if k == "OBJECT":
            obj = v
            continue
        if k == "END_OBJECT":
            obj = None
            continue
        key = f"{obj}.{k}" if obj else k
        out.setdefault(key, v)
    return out


def check_label(text, product):
    lab = parse_label(text)
    want = {
        "PDS_VERSION_ID": "PDS3",
        "RECORD_TYPE": "FIXED_LENGTH",
        "RECORD_BYTES": str(ROW_BYTES),
        "DATA_SET_ID": "MSL-M-DAN-2-EDR-V1.0",
        "INSTRUMENT_ID": "DAN",
        "PRODUCT_TYPE": "DAN_ACTIVE",
        "PRODUCT_ID": product.upper(),
        "SCIENCE_TABLE.INTERCHANGE_FORMAT": "BINARY",
        "SCIENCE_TABLE.ROW_BYTES": str(ROW_BYTES),
        "SCIENCE_TABLE.^STRUCTURE": "DAN_EDR_ACTIV.FMT",
    }
    for k, v in want.items():
        if lab.get(k) != v:
            raise ValueError(f"{product}: label {k}={lab.get(k)!r}, expected {v!r}")
    rows = int(lab["SCIENCE_TABLE.ROWS"])
    if int(lab["FILE_RECORDS"]) != rows or rows <= 0:
        raise ValueError(f"{product}: FILE_RECORDS {lab['FILE_RECORDS']} != ROWS {rows}")
    return rows, lab.get("MSL:PRODUCT_COMPLETION_STATUS", "")


def check_fmt(text):
    cols = {}
    for block in re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT\s*=\s*COLUMN", text, re.S):
        d = dict((m.group(1), m.group(2).strip())
                 for m in re.finditer(r"^\s*([A-Z_]+)\s*=\s*(\S+)", block, re.M))
        if "NAME" in d and "START_BYTE" in d:
            cols[d["NAME"]] = d
    for name, (start, nbytes, items) in FMT_EXPECT.items():
        d = cols.get(name)
        if d is None:
            raise ValueError(f"fmt: column {name} missing")
        if int(d["START_BYTE"]) != start or int(d["BYTES"]) != nbytes:
            raise ValueError(f"fmt: {name} START_BYTE/BYTES {d['START_BYTE']}/{d['BYTES']}")
        if d.get("DATA_TYPE") != "MSB_UNSIGNED_INTEGER":
            raise ValueError(f"fmt: {name} DATA_TYPE {d.get('DATA_TYPE')}")
        if items is not None and (int(d.get("ITEMS", 0)) != items or int(d.get("ITEM_BYTES", 0)) != 2):
            raise ValueError(f"fmt: {name} ITEMS/ITEM_BYTES")
    if FMT_EXPECT["FLETCH_CHECKSUM"][0] + 4 - 1 != ROW_BYTES:
        raise ValueError("fmt: row does not end at byte 4240")
    return len(cols)


def decode_product(data, label_rows):
    """Apply the selection rules to one product.

    Returns (status, payload, info). status 'ok' -> payload is the uint8
    sample bytes; otherwise status is the exclusion reason.
    """
    info = {"label_rows": label_rows, "file_bytes": len(data)}
    if len(data) != label_rows * ROW_BYTES:
        return "size_not_rows_x_4240", None, info
    out = bytearray()
    kept = dropped = dropped_nonzero = 0
    acc_min = acc_max = None
    max_v = 0
    frame_types = collections.Counter()
    binnings = collections.Counter()
    levels = collections.Counter()
    png_freq = collections.Counter()
    pulse_cfg = collections.Counter()
    nnp_min = nnp_max = None
    charge_max = 0
    for r in range(label_rows):
        o = r * ROW_BYTES
        acc = struct.unpack_from(">H", data, o + OFF_ACCUM)[0]
        vals = struct.unpack_from(">1024H", data, o + OFF_CTN)
        if acc < MIN_ACCUM:
            dropped += 1
            if any(vals):
                dropped_nonzero += 1
            continue
        kept += 1
        frame_types[data[o + OFF_FRAME_TYPE]] += 1
        binnings[(data[o + OFF_BIN_TIME], data[o + OFF_BIN_SCALING])] += 1
        levels[data[o + OFF_LEVELS]] += 1
        png_freq[data[o + OFF_PNG_FREQ]] += 1
        pulse_cfg[struct.unpack_from(">HH", data, o + OFF_PULSE_TIME)] += 1
        nnp = struct.unpack_from(">H", data, o + OFF_NUM_NORM)[0]
        nnp_min = nnp if nnp_min is None else min(nnp_min, nnp)
        nnp_max = nnp if nnp_max is None else max(nnp_max, nnp)
        charge_max = max(charge_max, data[o + OFF_PNG_CHARGE])
        acc_min = acc if acc_min is None else min(acc_min, acc)
        acc_max = acc if acc_max is None else max(acc_max, acc)
        m = max(vals)
        if m > max_v:
            max_v = m
        if m <= 255:
            out += bytes(vals)
    info.update({
        "rows_kept": kept, "rows_dropped_short": dropped,
        "rows_dropped_short_nonzero": dropped_nonzero,
        "accum_time_min": acc_min, "accum_time_max": acc_max, "max_value": max_v,
        "frame_types": {str(k): v for k, v in sorted(frame_types.items())},
        "binnings": {f"{a}/{b}": v for (a, b), v in sorted(binnings.items())},
        "levels": {str(k): v for k, v in sorted(levels.items())},
        "levels_min": min(levels) if levels else None,
        "levels_max": max(levels) if levels else None,
        "num_norm_pulses_min": nnp_min, "num_norm_pulses_max": nnp_max,
        "png_charge_time_max": charge_max,
        "png_frequency": {str(k): v for k, v in sorted(png_freq.items())},
        "pulse_time_max_pulses": {f"{a}/{b}": v for (a, b), v in sorted(pulse_cfg.items())},
    })
    if kept == 0:
        return "no_full_accumulation_rows", None, info
    if set(frame_types) != {ACTIVE_FRAME_TYPE}:
        return "frame_type_not_active", None, info
    if set(binnings) != {BINNING}:
        return "binning_not_10_71", None, info
    if set(levels) != {LEVELS}:
        return "detector_levels_not_240", None, info
    if nnp_max < MIN_NORM_PULSES:
        return "png_not_pulsing", None, info
    if max_v > 255:
        return "value_above_255", None, info
    if not any(out):
        return "all_zero_ctn", None, info
    return "ok", bytes(out), info


def read_sources(path):
    with open(path, newline="", encoding="ascii") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    for r in rows:
        if not re.fullmatch(r"data/sol\d{5}", r["rel_dir"]):
            raise ValueError(f"bad rel_dir {r['rel_dir']}")
        if not re.fullmatch(r"dn[ab]_\d{9}eac\d{11}_______m1", r["product"]):
            raise ValueError(f"bad product {r['product']}")
    return rows


def cmd_check_downloads(a):
    rows = read_sources(a.sources)
    anomalies = 0
    statuses = collections.Counter()
    for r in rows:
        base = os.path.join(a.download_dir, r["rel_dir"], r["product"])
        with open(base + ".lbl", encoding="latin-1") as fh:
            nrows, status = check_label(fh.read(), r["product"])
        statuses[status] += 1
        size = os.path.getsize(base + ".dat")
        if size != int(r["dat_bytes"]):
            raise SystemExit(f"FATAL: {r['product']}.dat size {size} != pinned {r['dat_bytes']}")
        if size != nrows * ROW_BYTES:
            anomalies += 1
            print(f"note: {r['product']}.dat is {size} bytes but label ROWS={nrows} "
                  f"(x4240={nrows * ROW_BYTES}); build excludes it")
    print(f"checked labels+dats={len(rows)} size_vs_rows_anomalies={anomalies} "
          f"completion_status={dict(statuses)}")


def cmd_build(a):
    rows = read_sources(a.sources)
    with open(a.fmt, encoding="latin-1") as fh:
        check_fmt(fh.read())
    sdir = os.path.join(a.data_root, "samples", a.dataset_id, SERIES_ID)
    idir = os.path.join(a.data_root, "index", a.dataset_id)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(idir, exist_ok=True)
    index, excluded = [], []
    binning_products = collections.Counter()
    levels_products = collections.Counter()
    levels_rows = collections.Counter()
    png_freq_rows = collections.Counter()
    pulse_cfg_rows = collections.Counter()
    gmax = 0
    hist = [0] * 256
    for r in rows:
        base = os.path.join(a.download_dir, r["rel_dir"], r["product"])
        with open(base + ".lbl", encoding="latin-1") as fh:
            nrows, _ = check_label(fh.read(), r["product"])
        with open(base + ".dat", "rb") as fh:
            data = fh.read()
        if len(data) != int(r["dat_bytes"]):
            raise SystemExit(f"FATAL: {r['product']}.dat size differs from the pin")
        status, payload, info = decode_product(data, nrows)
        for k in info.get("binnings", {}):
            binning_products[k] += 1
        for k, v in info.get("levels", {}).items():
            levels_products[k] += 1
            levels_rows[k] += v
        png_freq_rows.update(info.get("png_frequency", {}))
        pulse_cfg_rows.update(info.get("pulse_time_max_pulses", {}))
        base_row = {"sol": int(r["sol"]), "product": r["product"], **info}
        if status != "ok":
            excluded.append({"reason": status, **base_row})
            print(f"exclude {r['product']} reason={status} max={info.get('max_value')}")
            continue
        gmax = max(gmax, info["max_value"])
        for v in payload:
            hist[v] += 1
        rel = os.path.join("samples", a.dataset_id, SERIES_ID, r["product"] + ".bin")
        with open(os.path.join(a.data_root, rel), "wb") as fh:
            fh.write(payload)
        index.append({
            "dataset_id": a.dataset_id, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(payload),
            "value_count": len(payload), "shape": [info["rows_kept"], 64, 16],
            "min": min(payload), "max": info["max_value"],
            "zero_fraction": round(payload.count(0) / len(payload), 6), **base_row,
        })
    dom = binning_products.most_common(1)
    if not dom or dom[0][0] != f"{BINNING[0]}/{BINNING[1]}":
        raise SystemExit(f"FATAL: dominant binning is {dom}, expected 10/71")
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="ascii") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(idir, "excluded_products.jsonl"), "w", encoding="ascii") as fh:
        for row in excluded:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index)
    summary = {
        "sources": len(rows), "samples": len(index), "excluded": len(excluded),
        "excluded_reasons": dict(collections.Counter(e["reason"] for e in excluded)),
        "total_size_bytes": total, "global_max": gmax,
        "zero_fraction": round(hist[0] / total, 6) if total else None,
        "binning_products": dict(binning_products),
        "levels_products_all_sources": dict(levels_products),
        "levels_rows_all_sources": dict(levels_rows),
        "png_frequency_rows_all_sources": dict(png_freq_rows),
        "pulse_time_max_pulses_rows_all_sources": dict(pulse_cfg_rows),
        "num_norm_pulses_max_histogram_kept": dict(sorted(collections.Counter(
            r["num_norm_pulses_max"] for r in index).items())),
        "num_norm_pulses_min_histogram_kept": dict(sorted(collections.Counter(
            r["num_norm_pulses_min"] for r in index).items())),
        "levels_kept": dict(collections.Counter(str(r["levels_min"]) for r in index)),
        "sol_range_kept": [min(r["sol"] for r in index), max(r["sol"] for r in index)] if index else None,
        "rows_kept": sum(r["rows_kept"] for r in index),
        "rows_dropped_short": sum(r["rows_dropped_short"] for r in index),
        "rows_dropped_short_nonzero": sum(r["rows_dropped_short_nonzero"] for r in index),
        "accum_time_range": [min(r["accum_time_min"] for r in index),
                             max(r["accum_time_max"] for r in index)] if index else None,
        "rows_kept_histogram": dict(sorted(collections.Counter(r["rows_kept"] for r in index).items())),
        "value_histogram_head": hist[:16],
    }
    with open(os.path.join(idir, "build_summary.json"), "w", encoding="ascii") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))


def synth_row(frame=2, acc=200, bt=10, bs=71, vals=None, levels=240, nnp=198):
    row = bytearray(ROW_BYTES)
    row[OFF_FRAME_TYPE] = frame
    struct.pack_into(">H", row, OFF_ACCUM, acc)
    struct.pack_into(">H", row, OFF_NUM_NORM, nnp)
    row[OFF_LEVELS] = levels
    row[OFF_BIN_TIME] = bt
    row[OFF_BIN_SCALING] = bs
    vals = vals if vals is not None else [(i * 7) % 50 for i in range(N_CTN)]
    struct.pack_into(">1024H", row, OFF_CTN, *vals)
    struct.pack_into(">1024H", row, OFF_CTN + 2048, *[999] * N_CTN)  # CETN must be ignored
    return bytes(row)


def cmd_self_test(_a):
    v1 = [(i * 7) % 50 for i in range(N_CTN)]
    v2 = [(i * 13) % 256 for i in range(N_CTN)]
    data = (synth_row(vals=v1) + synth_row(acc=0, vals=[0] * N_CTN) + synth_row(acc=219, vals=v2)
            + synth_row(acc=1) + synth_row(acc=99, vals=[0] * N_CTN))
    st, payload, info = decode_product(data, 5)
    assert st == "ok", st
    assert payload == bytes(v1) + bytes(v2), "payload mismatch"
    assert info["rows_kept"] == 2 and info["rows_dropped_short"] == 3
    assert info["rows_dropped_short_nonzero"] == 1 and info["max_value"] == 255
    assert info["accum_time_min"] == 200 and info["accum_time_max"] == 219
    assert decode_product(data[:-10], 5)[0] == "size_not_rows_x_4240"
    assert decode_product(data, 4)[0] == "size_not_rows_x_4240"
    assert decode_product(synth_row(vals=[256] + [0] * 1023), 1)[0] == "value_above_255"
    assert decode_product(synth_row(frame=1), 1)[0] == "frame_type_not_active"
    assert decode_product(synth_row(bt=21, bs=23), 1)[0] == "binning_not_10_71"
    assert decode_product(synth_row(acc=1), 1)[0] == "no_full_accumulation_rows"
    assert decode_product(synth_row(acc=100), 1)[0] == "ok"
    assert decode_product(synth_row(vals=[0] * N_CTN), 1)[0] == "all_zero_ctn"
    # detector setting: any kept row with LEVELS != 240 excludes the product
    assert decode_product(synth_row(vals=v1) + synth_row(vals=v1, levels=245), 2)[0] == "detector_levels_not_240"
    assert decode_product(synth_row(levels=160), 1)[0] == "detector_levels_not_240"
    assert decode_product(synth_row(vals=v1) + synth_row(acc=0, levels=0), 2)[0] == "ok"
    # binning is checked before levels (sol-12 time-lattice scans keep their reason)
    assert decode_product(synth_row(bt=14, levels=245), 1)[0] == "binning_not_10_71"
    # generator never fired: every kept row has NUM_NORM_PULSES <= 1
    assert decode_product(synth_row(nnp=1) + synth_row(nnp=0) + synth_row(acc=0, nnp=500), 3)[0] == "png_not_pulsing"
    assert decode_product(synth_row(nnp=9), 1)[0] == "png_not_pulsing"
    # a low-pulse row inside a pulsing session is kept (post-pulse background row)
    st, payload, info = decode_product(synth_row(vals=v1) + synth_row(vals=v2, nnp=1), 2)
    assert st == "ok" and payload == bytes(v1) + bytes(v2) and info["num_norm_pulses_min"] == 1
    assert info["levels_min"] == info["levels_max"] == 240 and info["num_norm_pulses_max"] == 198
    # frame/binning anomalies on dropped (ACCUM_TIME=0) rows do not matter
    assert decode_product(synth_row(vals=v1) + synth_row(acc=0, frame=0, bt=1, bs=255), 2)[0] == "ok"
    lbl = ('PDS_VERSION_ID = PDS3\nRECORD_TYPE = FIXED_LENGTH\nRECORD_BYTES = 4240\nFILE_RECORDS = 4\n'
           'DATA_SET_ID = "MSL-M-DAN-2-EDR-V1.0"\nINSTRUMENT_ID = DAN\nPRODUCT_TYPE = DAN_ACTIVE\n'
           'PRODUCT_ID = "DNB_123456789EAC00010020000_______M1"\nOBJECT = SCIENCE_TABLE\n'
           'INTERCHANGE_FORMAT = BINARY\nROW_BYTES = 4240\nROWS = 4\n^STRUCTURE = "DAN_EDR_ACTIV.FMT"\n'
           'END_OBJECT = SCIENCE_TABLE\nEND\n')
    assert check_label(lbl, "dnb_123456789eac00010020000_______m1")[0] == 4
    try:
        check_label(lbl.replace("ROWS = 4", "ROWS = 5"), "dnb_123456789eac00010020000_______m1")
        raise AssertionError("ROWS mismatch accepted")
    except ValueError:
        pass
    fmt = ""
    for name, (start, nbytes, items) in FMT_EXPECT.items():
        fmt += f"OBJECT = COLUMN\n NAME = {name}\n BYTES = {nbytes}\n DATA_TYPE = MSB_UNSIGNED_INTEGER\n START_BYTE = {start}\n"
        if items:
            fmt += f" ITEMS = {items}\n ITEM_BYTES = 2\n"
        fmt += "END_OBJECT = COLUMN\n"
    assert check_fmt(fmt) == len(FMT_EXPECT)
    try:
        check_fmt(fmt.replace("START_BYTE = 139", "START_BYTE = 141"))
        raise AssertionError("bad fmt accepted")
    except ValueError:
        pass
    print("self-test ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    f = sub.add_parser("check-fmt")
    f.add_argument("--fmt", required=True)
    c = sub.add_parser("check-downloads")
    c.add_argument("--sources", required=True)
    c.add_argument("--download-dir", required=True)
    b = sub.add_parser("build")
    for k in ("--sources", "--fmt", "--download-dir", "--data-root", "--dataset-id"):
        b.add_argument(k, required=True)
    a = ap.parse_args()
    if a.cmd == "self-test":
        cmd_self_test(a)
    elif a.cmd == "check-fmt":
        with open(a.fmt, encoding="latin-1") as fh:
            print(f"fmt ok columns={check_fmt(fh.read())}")
    elif a.cmd == "check-downloads":
        cmd_check_downloads(a)
    else:
        cmd_build(a)


if __name__ == "__main__":
    main()
