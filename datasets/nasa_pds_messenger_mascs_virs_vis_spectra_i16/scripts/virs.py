#!/usr/bin/env python3
"""MESSENGER MASCS VIRS visible-channel raw EDR spectra: check and build.

Pure standard library. Subcommands:

  check  validate downloaded .dat/.lbl/.fmt files against sources.tsv
         (download.sh)
  build  decode every pinned product into one little-endian int16 sample
         (build.sh)

Row layout (label/virs.fmt, fixed 1102-byte records, big-endian):
  bytes 0..77   header: SEQ_COUNTER u16, SC_TIME u32, PACKET_SUBSECONDS u16,
                SPACECRAFT_POSITION_VECTOR 3xf32, SUN_POSITION_VECTOR 3xf32,
                TARGET_LATITUDE f32, TARGET_LONGITUDE f32, INT_TIME u16,
                INT_COUNT u16, PERIOD u16, DARK_FREQ u16, TEMP_1 f32,
                TEMP_2 f32, NIR_GAIN u16, OTHER_CHANNEL_ON u16, NIR_LAMP_ON u16,
                VIS_LAMP_ON u16, BINNING u16, START_PIXEL u16, END_PIXEL u16,
                SPECTRUM_NUMBER u16, SPECTRUM_MET u32, SPECTRUM_SUBSECONDS u16
  bytes 78..1101 SPECTRUM_DATA 512 x MSB_INTEGER (signed int16), zero padded
                after END_PIXEL.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import struct
import sys
from array import array

DATASET_ID = "nasa_pds_messenger_mascs_virs_vis_spectra_i16"
SERIES_ID = "virs_vis_edr_observation_dn_i16"
VOLUME_URL = "https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-mascs-2-virs-edr-v1/messmas_1001/"
MD5_TAB_URL = VOLUME_URL + "index/md5.tab"
FMT_URL = VOLUME_URL + "label/virs.fmt"
FMT_BYTES = 22240

ROW_BYTES = 1102
HEADER_BYTES = 78
N_PIX = 512
START_PIXEL = 0
END_PIXEL = 361
N_VALID = END_PIXEL - START_PIXEL + 1  # 362
HDR = struct.Struct(">HIH3f3fffHHHHffHHHHHHHHIH")
assert HDR.size == HEADER_BYTES
HDR_FIELDS = [
    "seq_counter", "sc_time", "packet_subseconds", "scx", "scy", "scz", "sunx", "suny", "sunz",
    "lat", "lon", "int_time", "int_count", "period", "dark_freq", "temp_1", "temp_2", "nir_gain",
    "other_channel_on", "nir_lamp_on", "vis_lamp_on", "binning", "start_pixel", "end_pixel",
    "spectrum_number", "spectrum_met", "spectrum_subseconds",
]
SPEC = struct.Struct(">%dh" % N_PIX)
SATURATED = 32767  # virs_edr2cdr: sat_pixels = where(virsarr eq 32767)
INVALID = 0        # virs_edr2cdr: "A value of 0 indicates invalid values in the EDR file"
MAX_INVALID_FRACTION = 0.001  # product-level gate on the 0 invalid marker
# Illumination gate: a non-dark spectrum is "lit" when its pixel sum exceeds the
# product's median dark-row pixel sum by more than LIT_MARGIN_DN per pixel.
# Products with fewer than MIN_LIT_FRACTION lit spectra (nightside / off-target
# passes holding only dark noise) are dropped.
LIT_MARGIN_DN = 50
MIN_LIT_FRACTION = 0.01

# Expected FMT column layout (name, START_BYTE 1-based, BYTES, DATA_TYPE).
FMT_COLUMNS = [
    ("SEQ_COUNTER", 1, 2, "MSB_UNSIGNED_INTEGER"), ("SC_TIME", 3, 4, "MSB_UNSIGNED_INTEGER"),
    ("PACKET_SUBSECONDS", 7, 2, "MSB_UNSIGNED_INTEGER"), ("SPACECRAFT_POSITION_VECTOR", 9, 12, "IEEE_REAL"),
    ("SUN_POSITION_VECTOR", 21, 12, "IEEE_REAL"), ("TARGET_LATITUDE", 33, 4, "IEEE_REAL"),
    ("TARGET_LONGITUDE", 37, 4, "IEEE_REAL"), ("INT_TIME", 41, 2, "MSB_UNSIGNED_INTEGER"),
    ("INT_COUNT", 43, 2, "MSB_UNSIGNED_INTEGER"), ("PERIOD", 45, 2, "MSB_UNSIGNED_INTEGER"),
    ("DARK_FREQ", 47, 2, "MSB_UNSIGNED_INTEGER"), ("TEMP_1", 49, 4, "IEEE_REAL"),
    ("TEMP_2", 53, 4, "IEEE_REAL"), ("NIR_GAIN", 57, 2, "MSB_UNSIGNED_INTEGER"),
    ("OTHER_CHANNEL_ON", 59, 2, "MSB_UNSIGNED_INTEGER"), ("NIR_LAMP_ON", 61, 2, "MSB_UNSIGNED_INTEGER"),
    ("VIS_LAMP_ON", 63, 2, "MSB_UNSIGNED_INTEGER"), ("BINNING", 65, 2, "MSB_UNSIGNED_INTEGER"),
    ("START_PIXEL", 67, 2, "MSB_UNSIGNED_INTEGER"), ("END_PIXEL", 69, 2, "MSB_UNSIGNED_INTEGER"),
    ("SPECTRUM_NUMBER", 71, 2, "MSB_UNSIGNED_INTEGER"), ("SPECTRUM_MET", 73, 4, "MSB_UNSIGNED_INTEGER"),
    ("SPECTRUM_SUBSECONDS", 77, 2, "MSB_UNSIGNED_INTEGER"), ("SPECTRUM_DATA", 79, 1024, "MSB_INTEGER"),
]

SOURCES_FIELDS = [
    "ordinal", "day", "phase", "mission_phase", "start_time", "dat_url", "dat_bytes", "dat_md5",
    "lbl_url", "lbl_bytes", "lbl_md5", "rows", "int_time", "period", "dark_freq", "dark_rows",
]


def parse_header(b):
    return dict(zip(HDR_FIELDS, HDR.unpack(b[:HEADER_BYTES])))


def is_dark(h):
    """Interleaved dark: every DARK_FREQ-th integration, i.e. (SN+1) % DARK_FREQ == 0."""
    df = h["dark_freq"]
    return df > 0 and (h["spectrum_number"] + 1) % df == 0


def count_dark(rows):
    return sum(1 for h in rows if is_dark(h))


def config_ok(rows):
    """Whole-product readout configuration filter: (ok, reason)."""
    if not rows:
        return False, "empty"
    h0 = rows[0]
    for i, h in enumerate(rows):
        if h["binning"] != 1 or h["start_pixel"] != START_PIXEL or h["end_pixel"] != END_PIXEL:
            return False, "readout_config"
        if h["nir_lamp_on"] != 0 or h["vis_lamp_on"] != 0:
            return False, "lamp_on"
        if h["spectrum_number"] != i:
            return False, "spectrum_number_sequence"
        if (h["int_time"], h["period"], h["dark_freq"]) != (h0["int_time"], h0["period"], h0["dark_freq"]):
            return False, "mixed_timing"
    if h0["int_time"] == 0 or h0["period"] < h0["int_time"]:
        return False, "timing_values"
    return True, ""


def parse_label(txt):
    out = {}
    for m in re.finditer(r"^\s*(\^?[A-Z_]+)\s*=\s*(.*?)\s*$", txt, re.M):
        k, v = m.group(1), m.group(2).strip().strip('"').strip()
        out.setdefault(k, v)
    return out


def label_ok(lab, dat_name, rows):
    stem = dat_name[:-4].upper()
    checks = [
        (lab.get("PDS_VERSION_ID") == "PDS3", "pds3"),
        (lab.get("RECORD_TYPE") == "FIXED_LENGTH", "record_type"),
        (lab.get("RECORD_BYTES") == str(ROW_BYTES), "record_bytes"),
        (lab.get("FILE_RECORDS") == str(rows), "file_records"),
        (lab.get("ROWS") == str(rows), "rows"),
        (lab.get("ROW_BYTES") == str(ROW_BYTES), "row_bytes"),
        (lab.get("COLUMNS") == "24", "columns"),
        (lab.get("PRODUCT_ID") == stem + "_DAT", "product_id"),
        (lab.get("^TABLE", "").upper() == stem + ".DAT", "table_pointer"),
        (lab.get("^STRUCTURE", "").upper() == "VIRS.FMT", "structure"),
        (lab.get("DATA_SET_ID") == "MESS-E/V/H-MASCS-2-VIRS-EDR-V1.0", "data_set_id"),
        (lab.get("STANDARD_DATA_PRODUCT_ID") == "VIRSVIS", "product_type"),
        (lab.get("PRODUCT_TYPE") == "EDR", "edr"),
        (lab.get("TARGET_NAME") == "MERCURY", "target"),
        (lab.get("MISSION_PHASE_NAME", "").startswith("MERCURY ORBIT"), "mission_phase"),
    ]
    for good, why in checks:
        if not good:
            return False, why
    return True, ""


def check_fmt(txt):
    objs = re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT", txt, re.S)
    got = []
    for o in objs:
        g = dict((k, v.strip()) for k, v in re.findall(r"^\s*([A-Z_]+)\s*=\s*(\S+)", o, re.M))
        got.append((g.get("NAME"), int(g.get("START_BYTE", 0)), int(g.get("BYTES", 0)), g.get("DATA_TYPE")))
    if got != FMT_COLUMNS:
        raise SystemExit(f"virs.fmt column layout changed: {got}")
    if "ITEMS          = 512" not in txt:
        raise SystemExit("virs.fmt SPECTRUM_DATA item count changed")


def read_sources(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"))
    if [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
        raise SystemExit("sources.tsv ordinals not consecutive")
    return rows


def local_name(url):
    return url.rsplit("/", 1)[1]


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_product(src, ddir, check_md5=True):
    """Validate one pinned product; return (label dict, raw table bytes)."""
    dat = os.path.join(ddir, local_name(src["dat_url"]))
    lbl = os.path.join(ddir, local_name(src["lbl_url"]))
    rows = int(src["rows"])
    for p, size, md5 in ((dat, src["dat_bytes"], src["dat_md5"]), (lbl, src["lbl_bytes"], src["lbl_md5"])):
        if not os.path.isfile(p) or os.path.getsize(p) != int(size):
            raise SystemExit(f"missing or wrong size: {p}")
        if check_md5 and md5_file(p) != md5:
            raise SystemExit(f"md5 mismatch: {p}")
    if int(src["dat_bytes"]) != rows * ROW_BYTES:
        raise SystemExit(f"FILE_RECORDS*1102 != size for {dat}")
    lab = parse_label(open(lbl, encoding="latin-1").read())
    ok, why = label_ok(lab, local_name(src["dat_url"]).lower(), rows)
    if not ok:
        raise SystemExit(f"label check failed ({why}) for {lbl}")
    raw = open(dat, "rb").read()
    hdrs = [parse_header(raw[i * ROW_BYTES:i * ROW_BYTES + HEADER_BYTES]) for i in range(rows)]
    ok, why = config_ok(hdrs)
    if not ok:
        raise SystemExit(f"readout configuration check failed ({why}) for {dat}")
    h0 = hdrs[0]
    if (h0["int_time"], h0["period"], h0["dark_freq"], count_dark(hdrs)) != (
            int(src["int_time"]), int(src["period"]), int(src["dark_freq"]), int(src["dark_rows"])):
        raise SystemExit(f"timing/dark pins changed for {dat}")
    return lab, raw, hdrs


def cmd_check(a):
    srcs = read_sources(a.sources)
    check_fmt(open(os.path.join(a.download_dir, "virs.fmt"), encoding="latin-1").read())
    for s in srcs:
        validate_product(s, a.download_dir, check_md5=False)  # download.sh already checked MD5
    print(f"check=ok products={len(srcs)} rows={sum(int(s['rows']) for s in srcs)}")


def decode_product(raw, rows):
    """Return (values list of int, per-product stats) for pixels 0..361 of every row."""
    vals = []
    for i in range(rows):
        sp = SPEC.unpack_from(raw, i * ROW_BYTES + HEADER_BYTES)
        if any(sp[N_VALID:]):
            raise SystemExit(f"non-zero padding after END_PIXEL in row {i}")
        vals.extend(sp[:N_VALID])
    return vals


def illumination(vals, hdrs):
    """Return (median dark-row pixel sum, lit spectrum count, non-dark spectrum count)."""
    dark_sums, light_sums = [], []
    for i, h in enumerate(hdrs):
        s = sum(vals[i * N_VALID:(i + 1) * N_VALID])
        (dark_sums if is_dark(h) else light_sums).append(s)
    dark_sums.sort()
    k = len(dark_sums)
    # exact median in half-integer arithmetic: stored doubled
    dmed2 = 2 * dark_sums[k // 2] if k % 2 else dark_sums[k // 2 - 1] + dark_sums[k // 2]
    lit = sum(1 for s in light_sums if 2 * s - dmed2 > 2 * LIT_MARGIN_DN * N_VALID)
    return dmed2, lit, len(light_sums)


def cmd_build(a):
    srcs = read_sources(a.sources)
    ddir = a.download_dir
    check_fmt(open(os.path.join(ddir, "virs.fmt"), encoding="latin-1").read())
    out_root = os.path.join(a.data_dir, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(a.data_dir, "index", DATASET_ID)
    flt_dir = os.path.join(a.data_dir, "filtered", DATASET_ID)
    for d in (out_root, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_root):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_root, f))
    index, dropped = [], []
    for s in srcs:
        lab, raw, hdrs = validate_product(s, ddir)
        rows = int(s["rows"])
        vals = decode_product(raw, rows)
        n_inv = sum(1 for v in vals if v == INVALID)
        n_sat = sum(1 for v in vals if v == SATURATED)
        name = local_name(s["dat_url"]).lower()[:-4]
        dmed2, n_lit, n_light = illumination(vals, hdrs)
        temps = sorted(h["temp_1"] for h in hdrs)
        temp_med = temps[len(temps) // 2]
        if n_inv > MAX_INVALID_FRACTION * len(vals) or min(vals) == max(vals):
            dropped.append({"product": name, "reason": "invalid_or_constant",
                            "invalid_zero_values": n_inv, "values": len(vals)})
            continue
        if n_lit < MIN_LIT_FRACTION * n_light:
            dropped.append({"product": name, "reason": "no_illuminated_spectra", "lit_spectra": n_lit,
                            "non_dark_spectra": n_light, "value_range": max(vals) - min(vals)})
            continue
        arr = array("h", vals)
        if sys.byteorder != "little":
            arr.byteswap()
        data = arr.tobytes()
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"{int(s['ordinal']):04d}_{name}.bin")
        with open(os.path.join(a.data_dir, rel), "wb") as fh:
            fh.write(data)
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(data), "value_count": len(vals),
            "shape": [rows, N_VALID], "product_id": lab["PRODUCT_ID"], "phase": s["phase"],
            "mission_phase": lab["MISSION_PHASE_NAME"], "start_time": lab["START_TIME"],
            "rows": rows, "int_time_50ms": int(s["int_time"]), "period_50ms": int(s["period"]),
            "dark_freq": int(s["dark_freq"]), "dark_rows": int(s["dark_rows"]),
            "dark_level_dn": round(dmed2 / (2 * N_VALID), 2), "lit_spectra": n_lit,
            "temp_1_median_c": round(temp_med, 3),
            "min": min(vals), "max": max(vals), "invalid_zero_values": n_inv, "saturated_values": n_sat,
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "products_pinned": len(srcs), "samples": len(index), "dropped": dropped,
        "values": sum(r["value_count"] for r in index), "bytes": sum(r["sample_size_bytes"] for r in index),
        "rows": sum(r["rows"] for r in index), "dark_rows": sum(r["dark_rows"] for r in index),
        "min": min(r["min"] for r in index), "max": max(r["max"] for r in index),
        "saturated_values": sum(r["saturated_values"] for r in index),
        "invalid_zero_values": sum(r["invalid_zero_values"] for r in index),
        "int_time_hist": {}, "phase_hist": {},
    }
    for r in index:
        summary["int_time_hist"][str(r["int_time_50ms"])] = summary["int_time_hist"].get(str(r["int_time_50ms"]), 0) + 1
        summary["phase_hist"][r["phase"]] = summary["phase_hist"].get(r["phase"], 0) + 1
    json.dump(summary, open(os.path.join(flt_dir, "build_summary.json"), "w"), indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "dropped"}, sort_keys=True))
    print(f"dropped={len(dropped)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--sources", required=True)
    c.add_argument("--download-dir", required=True)
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True)
    b.add_argument("--download-dir", required=True)
    b.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    {"check": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
