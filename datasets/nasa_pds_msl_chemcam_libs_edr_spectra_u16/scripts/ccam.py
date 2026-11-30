#!/usr/bin/env python3
"""MSL ChemCam LIBS cl5 EDR helpers: discovery selection, header checks, build.

Pure standard library. Network I/O is done by curl in discover.sh /
download.sh; this module only parses what curl fetched.

A cl5 product (APID 140 "CcamSpectra") is a PDS3 file with an attached ODL
label of LABEL_RECORDS fixed 2056-byte records, followed by one CCAM_LIBS_TABLE
row. Inside that row the CCAM_LIBS_DATA_CONTAINER holds REPETITIONS laser-shot
spectra, each CCAM_LIBS_SPECTRUM = 6444 x MSB_UNSIGNED_INTEGER (ITEM_BYTES 2).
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

DATASET_ID = "nasa_pds_msl_chemcam_libs_edr_spectra_u16"
SERIES_ID = "chemcam_libs_cl5_shot_spectra_u16"
BASE_URL = "https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-2-edr-v1/mslccm_0xxx/data"
RECORD_BYTES = 2056
PIXELS = 6444
SPECTRUM_BYTES = PIXELS * 2
ADC_MAX = 16383  # 14-bit ADC full scale
NAME_RE = re.compile(r"cl5_\d{9}edr_f\d{7}ccam\d{5}m\d\.dat")
SOL_RE = re.compile(r"sol\d{5}")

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
    "LASER_MODE": '"YES"',
    "DARK_SPECTRA_MODE": '"NONE"',
    "N_SHOTS_2_AVG": "0",
    "N_SHOTS_2_IGNORE": "0",
    "GAIN_NUMBER": "0",
    "SPEC_IMAGE_TYPE": "4",
}

# Quality policy (build and verify apply the same rule): a product whose
# brightest pixel over all shots is less than PLASMA_MIN_EXCESS DN above its
# most common value shows no laser-plasma emission and is dropped; a product
# with fewer than MIN_DISTINCT distinct values is degenerate and dropped.
PLASMA_MIN_EXCESS = 500
MIN_DISTINCT = 64


def odl_text(raw: bytes) -> str:
    """Return the attached ODL label text up to (excluding) the END line."""
    if not raw.startswith(b"ODL_VERSION_ID"):
        raise ValueError("not an attached-ODL ChemCam EDR (no ODL_VERSION_ID at byte 0)")
    end = raw.find(b"\r\nEND\r\n")
    if end < 0:
        raise ValueError("ODL END line not found")
    return raw[:end].decode("latin-1").replace("\r\n", "\n")


def top_keyword(text: str, key: str) -> str | None:
    m = re.search(r"^[ \t]*" + re.escape(key) + r"[ \t]*=[ \t]*(.*?)[ \t]*$", text, re.M)
    return m.group(1) if m else None


def parse_label(text: str) -> dict:
    """Validate the label against the kept configuration; return layout fields.

    Raises ValueError with a reason when the product is outside the regime.
    """
    for key, want in REQUIRED.items():
        got = top_keyword(text, key)
        if got != want:
            raise ValueError(f"{key}={got!r} (want {want})")
    label_records = int(top_keyword(text, "LABEL_RECORDS") or -1)
    file_records = int(top_keyword(text, "FILE_RECORDS") or -1)
    pointer = int(top_keyword(text, "^CCAM_LIBS_TABLE") or -1)
    n_shots = int(top_keyword(text, "N_SHOTS") or -1)
    if pointer != label_records + 1 or file_records <= label_records:
        raise ValueError("table pointer / record counts inconsistent")
    tables = re.findall(r"^OBJECT\s*=\s*CCAM_LIBS_TABLE\s*$(.*?)^END_OBJECT\s*=\s*CCAM_LIBS_TABLE\s*$", text, re.M | re.S)
    if len(tables) != 1:
        raise ValueError("expected exactly one CCAM_LIBS_TABLE object")
    table = tables[0]
    rows = re.search(r"^\s*ROWS\s*=\s*(\d+)\s*$", table, re.M)
    row_bytes = re.search(r"^\s*ROW_BYTES\s*=\s*(\d+)\s*$", table, re.M)
    if not rows or rows.group(1) != "1" or not row_bytes:
        raise ValueError("CCAM_LIBS_TABLE must have ROWS = 1")
    row_bytes = int(row_bytes.group(1))
    conts = re.findall(r'NAME\s*=\s*"CCAM_LIBS_DATA_CONTAINER"(.*?)END_OBJECT\s*=\s*COLUMN\s*END_OBJECT\s*=\s*CONTAINER', table, re.S)
    if len(conts) != 1:
        raise ValueError("expected exactly one CCAM_LIBS_DATA_CONTAINER")
    c = conts[0]
    reps = int(re.search(r"REPETITIONS\s*=\s*(\d+)", c).group(1))
    start = int(re.search(r"^\s*START_BYTE\s*=\s*(\d+)", c, re.M).group(1))
    nbytes = int(re.search(r"^\s*BYTES\s*=\s*(\d+)", c, re.M).group(1))
    col = c[c.find("OBJECT"):]
    want_col = {"NAME": '"CCAM_LIBS_SPECTRUM"', "DATA_TYPE": "MSB_UNSIGNED_INTEGER", "START_BYTE": "1",
                "BYTES": str(SPECTRUM_BYTES), "ITEMS": str(PIXELS), "ITEM_BYTES": "2"}
    for key, want in want_col.items():
        m = re.search(r"^\s*" + key + r"\s*=\s*(\S+)\s*$", col, re.M)
        if not m or m.group(1) != want:
            raise ValueError(f"spectrum column {key}={m.group(1) if m else None!r} (want {want})")
    if reps < 1 or reps != n_shots:
        raise ValueError(f"REPETITIONS {reps} != N_SHOTS {n_shots}")
    if nbytes != reps * SPECTRUM_BYTES:
        raise ValueError("container BYTES != REPETITIONS * 12888")
    if start - 1 + nbytes > row_bytes:
        raise ValueError("container overruns table row")
    data_offset = (pointer - 1) * RECORD_BYTES + start - 1
    if data_offset + nbytes > file_records * RECORD_BYTES:
        raise ValueError("container overruns file")
    return {
        "label_records": label_records,
        "file_records": file_records,
        "file_bytes": file_records * RECORD_BYTES,
        "table_pointer": pointer,
        "shots": reps,
        "container_start_byte": start,
        "data_offset": data_offset,
        "data_bytes": nbytes,
        "sol": int(top_keyword(text, "PLANET_DAY_NUMBER") or -1),
        "product_id": (top_keyword(text, "PRODUCT_ID") or "").strip('"'),
        "start_time": top_keyword(text, "START_TIME") or "",
        "focus_distance_mm": top_keyword(text, "INSTRUMENT_FOCUS_DISTANCE") or "",
    }


def decode(raw: bytes, layout: dict) -> list[int]:
    off, n = layout["data_offset"], layout["data_bytes"] // 2
    return list(struct.unpack_from(">%dH" % n, raw, off))


def quality(values: list[int]) -> dict:
    counts = collections.Counter(values)
    mode, mode_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    vmax, vmin = max(values), min(values)
    reasons = []
    if len(counts) < MIN_DISTINCT:
        reasons.append(f"distinct={len(counts)}<{MIN_DISTINCT}")
    if vmax - mode < PLASMA_MIN_EXCESS:
        reasons.append(f"max-mode={vmax - mode}<{PLASMA_MIN_EXCESS} (no plasma emission)")
    if vmax > ADC_MAX:
        reasons.append(f"max={vmax} above 14-bit ADC range")
    return {"min": vmin, "max": vmax, "mode": mode, "mode_fraction": mode_n / len(values),
            "distinct": len(counts), "saturated": counts.get(ADC_MAX, 0), "drop": reasons}


# ---------------------------------------------------------------- discovery

def cmd_candidates(a):
    """All cl5 .dat products listed in the volume MD5 manifest, sorted by (sol, name)."""
    out = []
    for line in open(a.md5, encoding="latin-1"):
        parts = line.strip().split()
        if len(parts) != 2:
            continue
        md5, path = parts
        segs = path.split("\\")
        if len(segs) == 4 and segs[1] == "data" and SOL_RE.fullmatch(segs[2]) and NAME_RE.fullmatch(segs[3]):
            out.append((segs[2], segs[3], md5.lower()))
    out.sort()
    with open(a.out, "w", encoding="utf-8") as f:
        for sol, name, md5 in out:
            f.write(f"{sol}\t{name}\t{md5}\n")
    print(f"candidates={len(out)} sols={len({o[0] for o in out})}", file=sys.stderr)


def load_candidates(path):
    return [line.rstrip("\n").split("\t") for line in open(path, encoding="utf-8")]


def windows(cands, n):
    size = len(cands) / n
    return [cands[int(i * size):int((i + 1) * size)] for i in range(n)]


def probe_status(probe_dir, name):
    p = Path(probe_dir) / (name + ".hdr")
    if not p.exists():
        return None, None
    raw = p.read_bytes()
    try:
        layout = parse_label(odl_text(raw))
    except ValueError as e:
        return False, str(e)
    if len(raw) < layout["label_records"] * RECORD_BYTES:
        return False, "probe shorter than label"
    return True, layout


def cmd_round(a):
    """Print the next product to probe in every unresolved window."""
    for win in windows(load_candidates(a.candidates), a.windows):
        for sol, name, md5 in win:
            ok, _ = probe_status(a.probe_dir, name)
            if ok is None:
                print(f"{name}\t{BASE_URL}/{sol}/{name}")
                break
            if ok:
                break


def cmd_finalize(a):
    rejects = collections.Counter()
    rows = []
    unresolved = 0
    for win in windows(load_candidates(a.candidates), a.windows):
        chosen = None
        for sol, name, md5 in win:
            ok, info = probe_status(a.probe_dir, name)
            if ok is None:
                break
            if not ok:
                rejects[re.sub(r"\d+", "N", info)[:60]] += 1
                continue
            chosen = (sol, name, md5, info)
            break
        if chosen is None:
            unresolved += 1
            continue
        sol, name, md5, lay = chosen
        if lay["product_id"].lower() + ".dat" != name or lay["sol"] != int(sol[3:]):
            raise SystemExit(f"{name}: PRODUCT_ID/sol mismatch with path")
        hdr = (Path(a.probe_dir) / (name + ".hdr")).read_bytes()[:lay["label_records"] * RECORD_BYTES]
        rows.append({
            "ordinal": len(rows) + 1, "product": name[:-4], "dat_filename": name,
            "dat_url": f"{BASE_URL}/{sol}/{name}", "file_bytes": lay["file_bytes"], "md5": md5,
            "sol": lay["sol"], "shots": lay["shots"], "label_records": lay["label_records"],
            "data_offset": lay["data_offset"], "label_sha256": hashlib.sha256(hdr).hexdigest(),
            "start_time": lay["start_time"], "focus_distance_mm": lay["focus_distance_mm"],
        })
    fields = list(rows[0].keys())
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(json.dumps({"windows": a.windows, "resolved": len(rows), "unresolved": unresolved,
                      "bytes": sum(r["file_bytes"] for r in rows),
                      "values": sum(r["shots"] for r in rows) * PIXELS,
                      "shots": dict(collections.Counter(r["shots"] for r in rows)),
                      "sols": len({r["sol"] for r in rows}),
                      "sol_range": [rows[0]["sol"], rows[-1]["sol"]],
                      "probe_rejects": dict(rejects)}, indent=1), file=sys.stderr)


# ---------------------------------------------------------------- build

def read_sources(path):
    return list(csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"))


def check_product(raw: bytes, r: dict) -> dict:
    """Full payload validation shared by download and build."""
    if len(raw) != int(r["file_bytes"]):
        raise ValueError(f"size {len(raw)} != pinned {r['file_bytes']}")
    if hashlib.md5(raw).hexdigest() != r["md5"]:
        raise ValueError("MD5 differs from the volume MD5 manifest")
    lay = parse_label(odl_text(raw))
    if hashlib.sha256(raw[:lay["label_records"] * RECORD_BYTES]).hexdigest() != r["label_sha256"]:
        raise ValueError("label differs from discovery probe")
    for k in ("shots", "data_offset", "file_bytes"):
        if lay[k] != int(r[k]):
            raise ValueError(f"{k} {lay[k]} != pinned {r[k]}")
    if lay["product_id"].lower() != r["product"]:
        raise ValueError("PRODUCT_ID differs from file name")
    return lay


def cmd_build(a):
    rows = read_sources(a.sources)
    ddir, sdir, data_root = Path(a.download_dir), Path(a.samples_dir), Path(a.data_root)
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)
    index, dropped = [], []
    tot_vals = tot_sat = 0
    mode_hist = collections.Counter()
    for r in rows:
        raw = (ddir / r["dat_filename"]).read_bytes()
        try:
            lay = check_product(raw, r)
        except ValueError as e:
            raise SystemExit(f"{r['dat_filename']}: {e}")
        vals = decode(raw, lay)
        q = quality(vals)
        if q["drop"]:
            dropped.append({"product": r["product"], "sol": int(r["sol"]), "reasons": q["drop"]})
            print(f"drop {r['product']}: {'; '.join(q['drop'])}")
            continue
        out = sdir / f"{int(r['ordinal']):04d}_sol{int(r['sol']):05d}_{r['product']}.bin"
        payload = struct.pack("<%dH" % len(vals), *vals)
        out.write_bytes(payload)
        tot_vals += len(vals)
        tot_sat += q["saturated"]
        mode_hist[q["mode"] // 50 * 50] += 1
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, data_root),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(payload), "value_count": len(vals),
            "shape": [lay["shots"], PIXELS], "axes": ["laser_shot", "ccd_pixel_uv_vio_vnir"],
            "sol": int(r["sol"]), "product_id": r["product"], "start_time": r["start_time"],
            "source_url": r["dat_url"], "source_md5": r["md5"],
            "min": q["min"], "max": q["max"], "mode": q["mode"], "distinct_values": q["distinct"],
            "saturated_values": q["saturated"], "sha256": hashlib.sha256(payload).hexdigest(),
        })
    with open(a.index, "w", encoding="utf-8") as f:
        for rec in index:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "products_pinned": len(rows),
        "samples": len(index), "dropped": dropped,
        "value_count": tot_vals, "total_size_bytes": tot_vals * 2,
        "shots_hist": dict(collections.Counter(str(x["shape"][0]) for x in index)),
        "sol_range": [min(x["sol"] for x in index), max(x["sol"] for x in index)] if index else None,
        "distinct_sols": len({x["sol"] for x in index}),
        "saturated_values": tot_sat, "saturation_fraction": tot_sat / tot_vals if tot_vals else 0,
        "global_max": max((x["max"] for x in index), default=0),
        "global_min": min((x["min"] for x in index), default=0),
        "product_mode_hist_50dn": {str(k): v for k, v in sorted(mode_hist.items())},
    }
    Path(a.stats).write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "dropped"}, indent=1))
    print(f"dropped={len(dropped)}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("candidates"); s.add_argument("--md5", required=True); s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_candidates)
    for name, fn in (("round", cmd_round), ("finalize", cmd_finalize)):
        s = sub.add_parser(name); s.add_argument("--candidates", required=True); s.add_argument("--probe-dir", required=True)
        s.add_argument("--windows", type=int, default=500)
        if name == "finalize":
            s.add_argument("--out", required=True)
        s.set_defaults(fn=fn)
    s = sub.add_parser("build")
    for k in ("sources", "download-dir", "samples-dir", "index", "stats", "data-root"):
        s.add_argument("--" + k, required=True)
    s.set_defaults(fn=cmd_build)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
