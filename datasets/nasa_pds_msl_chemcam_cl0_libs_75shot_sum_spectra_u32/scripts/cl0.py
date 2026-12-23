#!/usr/bin/env python3
"""MSL ChemCam cl0 EDR helpers: candidate plan, product checks, build.

Pure standard library. Network I/O is done by curl in discover.sh and
download.sh; this module only parses what curl fetched.

A cl0 product (APID 140 "CcamSpectra", SPEC_IMAGE_TYPE 3 = "1D average
spectra") is a PDS3 file with an attached ODL label of LABEL_RECORDS fixed
2056-byte records, followed by one CCAM_LIBS_TABLE row. Inside that row:
  CCAM_LIBS_HEADER         32 bytes (ccam_libs_header_v4.fmt, 1-based START_BYTE)
  CCAM_LIBS_DATA_CONTAINER 1 x CCAM_LIBS_SPECTRUM = 6444 x MSB_UNSIGNED_INTEGER (4 bytes)
Every cl0 product of the volume is a laser-off (LASER_MODE "NO") passive
spectrum: the body unit sums N_SHOTS_2_AVG CCD exposures on board and stores
the sum as uint32.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_msl_chemcam_cl0_libs_75shot_sum_spectra_u32"
SERIES_ID = "chemcam_cl0_passive_75exp_sum_spectra_u32"
BASE_URL = "https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-2-edr-v1/mslccm_0xxx/data"
RECORD_BYTES = 2056
PIXELS = 6444
SPECTRUM_BYTES = PIXELS * 4
N_EXPOSURES = 75
SUM_MAX = N_EXPOSURES * 16383  # 75 sums of a 14-bit ADC reading = 1,228,725
NAME_RE = re.compile(r"cl0_\d{9}edr_f\d{7}ccam\d{5}m\d\.dat")
SOL_RE = re.compile(r"sol\d{5}")
SLOTS_PER_SOL = 2
CANDIDATE_FRACTIONS = ((1, 2), (1, 6), (5, 6))  # positions inside a half, in priority order

# Acquisition configuration every kept product must declare (exact ODL text).
REQUIRED = {
    "ODL_VERSION_ID": "ODL3",
    "RECORD_TYPE": "FIXED_LENGTH",
    "RECORD_BYTES": "2056",
    "DATA_SET_ID": '"MSL-M-CHEMCAM-LIBS-2-EDR-V1.0"',
    "INSTRUMENT_ID": '"CHEMCAM_LIBS"',
    "INSTRUMENT_VERSION_ID": '"FM"',
    "APPLICATION_PROCESS_ID": "140",
    "APPLICATION_PROCESS_NAME": '"CcamSpectra"',
    "PRODUCT_COMPLETION_STATUS": '"COMPLETE_CHECKSUM_PASS"',
    "INSTRUMENT_MODE_ID": '"SPECTRAL_DATA"',
    "LASER_MODE": '"NO"',
    "DARK_SPECTRA_MODE": '"PRE_ONLY"',
    "INSTRUMENT_FOCUS_MODE": '"NO_FOCUS"',
    "N_SHOTS": "75",
    "N_SHOTS_2_AVG": "75",
    "N_SHOTS_2_IGNORE": "0",
    "GAIN_NUMBER": "0",
    "SPEC_IMAGE_TYPE": "3",
}

# Binary CCAM_LIBS_HEADER values every kept product must carry (0-based
# offsets = START_BYTE - 1 of ccam_libs_header_v4.fmt).
HEADER_REQUIRED = {
    "BYTECOUNT": (0, 4, 25808),
    "BYTECOUNT2": (8, 4, 25796),
    "DATAID": (12, 1, 0xDD),
    "SPECTYPE": (14, 1, 3),       # 3 = "1D average spectra"
    "DPBYTECOUNT": (16, 4, 25792),
    "SNSHOTS": (28, 1, 75),
    "SNAVERGED": (29, 1, 75),
    "SSKIPPED": (30, 1, 0),
}

# Signal rule (build and verify apply the same rule): the illuminated passive
# spectra peak at 0.40-1.23 million summed DN; a separate population of
# dark-like frames peaks at 0.07-0.08 million. A candidate whose maximum is
# below SIGNAL_MIN_MAX is skipped as a low-signal frame; one with fewer than
# MIN_DISTINCT distinct values is degenerate; one with any value above
# SUM_MAX is impossible for a 75 x 14-bit sum and is rejected.
SIGNAL_MIN_MAX = 200_000
MIN_DISTINCT = 1000


def odl_text(raw: bytes) -> str:
    if not raw.startswith(b"ODL_VERSION_ID"):
        raise ValueError("not an attached-ODL ChemCam EDR (no ODL_VERSION_ID at byte 0)")
    end = raw.find(b"\r\nEND\r\n")
    if end < 0:
        raise ValueError("ODL END line not found")
    return raw[:end].decode("latin-1").replace("\r\n", "\n")


def top_keyword(text: str, key: str) -> str | None:
    m = re.search(r"^[ \t]*" + re.escape(key) + r"[ \t]*=[ \t]*(.*?)[ \t]*$", text, re.M)
    return m.group(1) if m else None


def container(table: str, name: str) -> str:
    found = re.findall(r'^\s*OBJECT\s*=\s*CONTAINER\s*$\s*NAME\s*=\s*"' + name + r'"(.*?)^\s*END_OBJECT\s*=\s*CONTAINER\s*$',
                       table, re.M | re.S)
    if len(found) != 1:
        raise ValueError(f"expected exactly one {name} container")
    return found[0]


def field(block: str, key: str) -> str | None:
    m = re.search(r"^\s*" + key + r"\s*=\s*(\S+)\s*$", block, re.M)
    return m.group(1) if m else None


def parse_label(text: str) -> dict:
    """Validate the label against the kept configuration; return layout fields."""
    for key, want in REQUIRED.items():
        got = top_keyword(text, key)
        if got != want:
            raise ValueError(f"{key}={got!r} (want {want})")
    label_records = int(top_keyword(text, "LABEL_RECORDS") or -1)
    file_records = int(top_keyword(text, "FILE_RECORDS") or -1)
    pointer = int(top_keyword(text, "^CCAM_LIBS_TABLE") or -1)
    if pointer != label_records + 1 or file_records <= label_records:
        raise ValueError("table pointer / record counts inconsistent")
    tables = re.findall(r"^OBJECT\s*=\s*CCAM_LIBS_TABLE\s*$(.*?)^END_OBJECT\s*=\s*CCAM_LIBS_TABLE\s*$", text, re.M | re.S)
    if len(tables) != 1:
        raise ValueError("expected exactly one CCAM_LIBS_TABLE object")
    table = tables[0]
    if field(table, "ROWS") != "1" or field(table, "ROW_BYTES") is None:
        raise ValueError("CCAM_LIBS_TABLE must have ROWS = 1")
    row_bytes = int(field(table, "ROW_BYTES"))
    hdr = container(table, "CCAM_LIBS_HEADER")
    if field(hdr, "BYTES") != "32" or field(hdr, "REPETITIONS") != "1":
        raise ValueError("CCAM_LIBS_HEADER is not one 32-byte structure")
    hdr_start = int(field(hdr, "START_BYTE"))
    cont = container(table, "CCAM_LIBS_DATA_CONTAINER")
    col = cont[cont.find("OBJECT"):]
    want_col = {"NAME": '"CCAM_LIBS_SPECTRUM"', "DATA_TYPE": "MSB_UNSIGNED_INTEGER", "START_BYTE": "1",
                "BYTES": str(SPECTRUM_BYTES), "ITEMS": str(PIXELS), "ITEM_BYTES": "4"}
    for key, want in want_col.items():
        got = field(col, key)
        if got != want:
            raise ValueError(f"spectrum column {key}={got!r} (want {want})")
    head = cont[:cont.find("OBJECT")]
    if field(head, "REPETITIONS") != "1" or field(head, "BYTES") != str(SPECTRUM_BYTES):
        raise ValueError("data container is not one 6444 x uint32 spectrum")
    start = int(field(head, "START_BYTE"))
    if hdr_start + 32 != start or start - 1 + SPECTRUM_BYTES > row_bytes:
        raise ValueError("header/container layout inconsistent")
    table_offset = (pointer - 1) * RECORD_BYTES
    data_offset = table_offset + start - 1
    if data_offset + SPECTRUM_BYTES > file_records * RECORD_BYTES:
        raise ValueError("container overruns file")
    return {
        "label_records": label_records,
        "file_records": file_records,
        "file_bytes": file_records * RECORD_BYTES,
        "header_offset": table_offset + hdr_start - 1,
        "data_offset": data_offset,
        "sol": int(top_keyword(text, "PLANET_DAY_NUMBER") or -1),
        "product_id": (top_keyword(text, "PRODUCT_ID") or "").strip('"'),
        "start_time": top_keyword(text, "START_TIME") or "",
        "sclk": (top_keyword(text, "SPACECRAFT_CLOCK_START_COUNT") or "").strip('"'),
        "sequence_id": (top_keyword(text, "SEQUENCE_ID") or "").strip('"'),
        "instrument_elevation_deg": top_keyword(text, "INSTRUMENT_ELEVATION") or "",
        "focus_mode": (top_keyword(text, "INSTRUMENT_FOCUS_MODE") or "").strip('"'),
    }


def check_header(raw: bytes, lay: dict) -> dict:
    h = raw[lay["header_offset"]:lay["header_offset"] + 32]
    if len(h) != 32:
        raise ValueError("truncated CCAM_LIBS_HEADER")
    got = {}
    for name, (off, size, want) in HEADER_REQUIRED.items():
        val = int.from_bytes(h[off:off + size], "big")
        if val != want:
            raise ValueError(f"header {name}={val} (want {want})")
        got[name] = val
    sstart, send = struct.unpack(">II", h[20:28])
    if send <= sstart:
        raise ValueError("header SEND <= SSTART")
    got["SSTART"], got["SEND"] = sstart, send
    return got


def decode(raw: bytes, lay: dict) -> tuple:
    return struct.unpack_from(">%dI" % PIXELS, raw, lay["data_offset"])


def signal(values) -> dict:
    distinct = len(set(values))
    vmax, vmin = max(values), min(values)
    reasons = []
    if vmax > SUM_MAX:
        reasons.append(f"max={vmax}>{SUM_MAX} (impossible 75x14-bit sum)")
    if distinct < MIN_DISTINCT:
        reasons.append(f"distinct={distinct}<{MIN_DISTINCT}")
    if vmax < SIGNAL_MIN_MAX:
        reasons.append(f"max={vmax}<{SIGNAL_MIN_MAX} (low-signal dark-like frame)")
    return {"min": vmin, "max": vmax, "distinct": distinct,
            "at_sum_max": sum(1 for v in values if v == SUM_MAX), "skip": reasons}


# ---------------------------------------------------------------- plan

def cmd_plan(a):
    """Pin up to 3 candidates per half-sol slot from the volume MD5 manifest."""
    bysol = collections.defaultdict(list)
    for line in open(a.md5, encoding="latin-1"):
        parts = line.strip().split()
        if len(parts) != 2:
            continue
        md5, path = parts
        segs = path.split("\\")
        if len(segs) == 4 and segs[1] == "data" and SOL_RE.fullmatch(segs[2]) and NAME_RE.fullmatch(segs[3]):
            bysol[segs[2]].append((segs[3], md5.lower()))
    rows, slot = [], 0
    for sol in sorted(bysol):
        prods = sorted(bysol[sol])
        n = len(prods)
        halves = [prods] if n == 1 else [prods[:n // 2], prods[n // 2:]]
        for half_no, half in enumerate(halves, 1):
            slot += 1
            m = len(half)
            pos = []
            for num, den in CANDIDATE_FRACTIONS:
                p = min(m - 1, (num * m) // den)
                if p not in pos:
                    pos.append(p)
            for prio, p in enumerate(pos, 1):
                name, md5 = half[p]
                rows.append({"slot": slot, "sol": int(sol[3:]), "half": half_no, "priority": prio,
                             "half_size": m, "position": p, "product": name[:-4], "dat_filename": name,
                             "dat_url": f"{BASE_URL}/{sol}/{name}", "md5": md5})
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(json.dumps({"cl0_products": sum(len(v) for v in bysol.values()), "sols": len(bysol),
                      "slots": slot, "candidates": len(rows)}), file=sys.stderr)


# ---------------------------------------------------------------- build

def read_sources(path):
    return list(csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"))


def check_transport(raw: bytes, r: dict) -> None:
    """Payload validation shared by download and build (any cl0 product)."""
    if hashlib.md5(raw).hexdigest() != r["md5"]:
        raise ValueError("MD5 differs from the volume MD5 manifest")
    text = odl_text(raw)
    if top_keyword(text, "RECORD_BYTES") != "2056":
        raise ValueError("RECORD_BYTES != 2056")
    frec = int(top_keyword(text, "FILE_RECORDS") or -1)
    # One archived product (cl0_776201380edr_f1080792ccam02266m1, MD5 in the
    # volume manifest includes it) carries a single stray LF after its last
    # 2056-byte record; tolerate exactly that, nothing else.
    if len(raw) != frec * RECORD_BYTES and not (
            len(raw) == frec * RECORD_BYTES + 1 and raw[-1:] == b"\n"):
        raise ValueError(f"size {len(raw)} != FILE_RECORDS*2056")
    if (top_keyword(text, "PRODUCT_ID") or "").strip('"').lower() != r["product"]:
        raise ValueError("PRODUCT_ID differs from file name")
    if top_keyword(text, "DATA_SET_ID") != '"MSL-M-CHEMCAM-LIBS-2-EDR-V1.0"':
        raise ValueError("wrong DATA_SET_ID")


def evaluate(raw: bytes, r: dict):
    """Return (layout, header, values, signal) or raise ValueError with the skip reason."""
    check_transport(raw, r)
    lay = parse_label(odl_text(raw))
    if lay["sol"] != int(r["sol"]):
        raise ValueError("PLANET_DAY_NUMBER differs from sol directory")
    hdr = check_header(raw, lay)
    vals = decode(raw, lay)
    sig = signal(vals)
    if sig["skip"]:
        raise ValueError("; ".join(sig["skip"]))
    return lay, hdr, vals, sig


def cmd_build(a):
    rows = read_sources(a.sources)
    ddir, sdir, data_root = Path(a.download_dir), Path(a.samples_dir), Path(a.data_root)
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)
    slots = collections.OrderedDict()
    for r in rows:
        slots.setdefault(int(r["slot"]), []).append(r)
    index, unresolved = [], []
    skip_reasons = collections.Counter()
    tot_vals = 0
    for slot, cands in slots.items():
        cands.sort(key=lambda r: int(r["priority"]))
        chosen, why = None, []
        for r in cands:
            raw = (ddir / r["dat_filename"]).read_bytes()
            try:
                chosen = (r,) + evaluate(raw, r)
                break
            except ValueError as e:
                why.append(f"{r['product']}: {e}")
                skip_reasons[re.sub(r"\d+", "N", str(e))[:70]] += 1
        if chosen is None:
            unresolved.append({"slot": slot, "sol": int(cands[0]["sol"]), "half": int(cands[0]["half"]), "skipped": why})
            continue
        r, lay, hdr, vals, sig = chosen
        out = sdir / f"{slot:04d}_sol{int(r['sol']):05d}_h{r['half']}_{r['product']}.bin"
        payload = struct.pack("<%dI" % len(vals), *vals)
        out.write_bytes(payload)
        tot_vals += len(vals)
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, data_root),
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(payload), "value_count": len(vals),
            "shape": [PIXELS], "axes": ["ccd_pixel_uv_vio_vnir"],
            "slot": slot, "sol": int(r["sol"]), "half": int(r["half"]), "priority": int(r["priority"]),
            "product_id": r["product"], "sclk": lay["sclk"], "start_time": lay["start_time"],
            "sequence_id": lay["sequence_id"], "instrument_elevation_deg": lay["instrument_elevation_deg"],
            "integration_ticks": hdr["SEND"] - hdr["SSTART"],
            "source_url": r["dat_url"], "source_md5": r["md5"],
            "min": sig["min"], "max": sig["max"], "distinct_values": sig["distinct"],
            "values_at_sum_max": sig["at_sum_max"], "values_above_u16": sum(1 for v in vals if v > 65535),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
    with open(a.index, "w", encoding="utf-8") as f:
        for rec in index:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    above = sum(x["values_above_u16"] for x in index)
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "slots": len(slots), "candidates": len(rows),
        "samples": len(index), "unresolved_slots": unresolved,
        "candidate_skip_reasons": dict(skip_reasons.most_common()),
        "value_count": tot_vals, "total_size_bytes": tot_vals * 4,
        "chosen_priority_hist": dict(collections.Counter(str(x["priority"]) for x in index)),
        "sol_range": [min(x["sol"] for x in index), max(x["sol"] for x in index)] if index else None,
        "distinct_sols": len({x["sol"] for x in index}),
        "elevation_sign_hist": dict(collections.Counter(
            ("ground" if float(x["instrument_elevation_deg"]) < 0 else "sky") if x["instrument_elevation_deg"] else "unk"
            for x in index)),
        "values_above_u16": above, "fraction_above_u16": above / tot_vals if tot_vals else 0,
        "values_at_sum_max": sum(x["values_at_sum_max"] for x in index),
        "global_max": max((x["max"] for x in index), default=0),
        "global_min": min((x["min"] for x in index), default=0),
        "max_hist_100k": dict(sorted(collections.Counter(str(x["max"] // 100000 * 100000) for x in index).items())),
    }
    Path(a.stats).write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "unresolved_slots"}, indent=1))
    print(f"unresolved_slots={len(unresolved)}")
    if not index:
        raise SystemExit("no samples produced")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("plan"); s.add_argument("--md5", required=True); s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_plan)
    s = sub.add_parser("build")
    for k in ("sources", "download-dir", "samples-dir", "index", "stats", "data-root"):
        s.add_argument("--" + k, required=True)
    s.set_defaults(fn=cmd_build)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
