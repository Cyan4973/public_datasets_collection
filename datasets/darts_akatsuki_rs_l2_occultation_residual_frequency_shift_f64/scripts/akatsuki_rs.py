#!/usr/bin/env python3
"""Akatsuki (VCO) RS Level-2 occultation Doppler tables (DARTS PDS3
VCO-V-RS-3-OCC-V1.0): zip validation (download.sh) and sample build (build.sh).

Pure standard library. Subcommands:

  validate --volume vcors_100N --zip PATH   strict check of one downloaded volume zip
  build                                     emit one float64 sample per selected pass

The primary series is column 'RESIDUAL CALIBRATED X-BAND FREQUENCY SHIFT'
(Hz, F15.6) of each DOPPLER_TABLE, located by NAME in the detached label and
sliced by its START_BYTE/BYTES (never by a hard-coded token index).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import struct
import sys
import zipfile
from decimal import Decimal
from pathlib import Path

DATASET_ID = "darts_akatsuki_rs_l2_occultation_residual_frequency_shift_f64"
SERIES_ID = "akatsuki_rs_udsc64_residual_xband_frequency_shift_f64"

RESIDUAL_NAME = "RESIDUAL CALIBRATED X-BAND FREQUENCY SHIFT"
OBSERVED_NAME = "OBSERVED X-BAND ANTENNA FREQUENCY"
PREDICTED_NAME = "PREDICTED X-BAND ANTENNA FREQUENCY"
SIGNAL_NAME = "SIGNAL LEVEL X-BAND"
SAMPLE_NAME = "SAMPLE_NUMBER"

RECORD_BYTES = 276
N_COLUMNS = 17
# Pinned column-12 layout (identical in all 84 labels, probed 2026-12-25).
RESIDUAL_START = 192
RESIDUAL_BYTES = 15
OBSERVED_INVALID = Decimal("-999999999.999999")
# Values that look like PDS fill constants used by other columns of this table.
SENTINEL_LIKE = (
    Decimal("-9.999999"), Decimal("-999.999999"), Decimal("-9999.999999"),
    Decimal("-99999.999999"), Decimal("-999999999.999999"),
)
# Loose sanity bound only (F15.6 itself allows ~1e8). Real published residuals
# exceed 50 kHz: rs_20160415_031000_udsc64 row 18204 is -50063.883484 Hz and
# satisfies observed - predicted exactly (open-loop fit after loss of signal).
ABS_LIMIT = 1_000_000.0      # Hz
LARGE_HZ = 10_000.0          # rows above this are counted and logged (kept)
RESID_TOL = Decimal("0.000002")  # |obs - pred - residual| tolerance (two 1e-6 roundings)
F156 = re.compile(rb"^ *-?[0-9]+\.[0-9]{6}$")
F176 = re.compile(rb"^ *-?[0-9]+\.[0-9]{6}$")


class RecipeError(Exception):
    pass


# --------------------------------------------------------------------------
# PDS3 label parsing
# --------------------------------------------------------------------------

def _strip_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def parse_pds3_label(text: str) -> dict:
    """Return {'keys': {...}, 'objects': [ {'type':..., 'keys':..., 'objects': [...]}, ...]}.

    Handles multi-line quoted strings and {...} sets. Values keep their raw
    text with surrounding double quotes removed."""
    text = _strip_comments(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    root = {"type": "ROOT", "keys": {}, "objects": []}
    stack = [root]
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip():
            continue
        if line.strip() == "END":
            break
        m = re.match(r"^\s*([A-Za-z0-9_:^]+)\s*=\s*(.*)$", line)
        if not m:
            raise RecipeError(f"label: unparsable line {i}: {line!r}")
        key, val = m.group(1), m.group(2).strip()
        if val.startswith('"'):
            while val.count('"') < 2:
                if i >= len(lines):
                    raise RecipeError("label: unterminated string")
                val += "\n" + lines[i]
                i += 1
            val = val.strip()
            if not val.endswith('"'):
                raise RecipeError(f"label: trailing text after string for {key}")
            val = val[1:-1]
        elif val.startswith("{"):
            while "}" not in val:
                if i >= len(lines):
                    raise RecipeError("label: unterminated set")
                val += " " + lines[i].strip()
                i += 1
        if key == "OBJECT":
            obj = {"type": val, "keys": {}, "objects": []}
            stack[-1]["objects"].append(obj)
            stack.append(obj)
        elif key == "END_OBJECT":
            if len(stack) < 2 or stack[-1]["type"] != val:
                raise RecipeError(f"label: END_OBJECT {val} does not close {stack[-1]['type']}")
            stack.pop()
        else:
            if key in stack[-1]["keys"]:
                raise RecipeError(f"label: duplicate key {key}")
            stack[-1]["keys"][key] = val
    if len(stack) != 1:
        raise RecipeError("label: unclosed OBJECT")
    return root


def check_label(text: str, product: dict) -> dict:
    """Validate one detached label against the pinned product row; return
    the byte layout of the columns we read (0-based slices)."""
    lab = parse_pds3_label(text)
    k = lab["keys"]
    name = product["product"]

    def need(cond, msg):
        if not cond:
            raise RecipeError(f"{name}.lbl: {msg}")

    need(k.get("PDS_VERSION_ID") == "PDS3", "not PDS3")
    need(k.get("DATA_SET_ID") == "VCO-V-RS-3-OCC-V1.0", f"DATA_SET_ID {k.get('DATA_SET_ID')}")
    need(k.get("FILE_NAME") == name + ".tab", f"FILE_NAME {k.get('FILE_NAME')}")
    need(k.get("^DOPPLER_TABLE") == name + ".tab", f"^DOPPLER_TABLE {k.get('^DOPPLER_TABLE')}")
    need(k.get("RECORD_TYPE") == "FIXED_LENGTH", "RECORD_TYPE")
    need(k.get("RECORD_BYTES") == str(RECORD_BYTES), f"RECORD_BYTES {k.get('RECORD_BYTES')}")
    need(k.get("FILE_RECORDS") == product["file_records"],
         f"FILE_RECORDS {k.get('FILE_RECORDS')} != pinned {product['file_records']}")
    need(k.get("VCO:GROUND_STATION") == product["station"],
         f"VCO:GROUND_STATION {k.get('VCO:GROUND_STATION')} != pinned {product['station']}")
    need(k.get("INSTRUMENT_ID") == "RS" and k.get("INSTRUMENT_HOST_ID") == "VCO", "instrument")
    need(k.get("START_TIME") == product["start_time"], f"START_TIME {k.get('START_TIME')}")
    need(k.get("STOP_TIME") == product["stop_time"], f"STOP_TIME {k.get('STOP_TIME')}")
    tables = [o for o in lab["objects"] if o["type"] == "DOPPLER_TABLE"]
    need(len(tables) == 1, "expected one DOPPLER_TABLE object")
    t = tables[0]
    tk = t["keys"]
    need(tk.get("INTERCHANGE_FORMAT") == "ASCII", "INTERCHANGE_FORMAT")
    need(tk.get("ROW_BYTES") == str(RECORD_BYTES), f"ROW_BYTES {tk.get('ROW_BYTES')}")
    need(tk.get("ROWS") == product["file_records"], f"ROWS {tk.get('ROWS')} != FILE_RECORDS")
    need(tk.get("COLUMNS") == str(N_COLUMNS), f"COLUMNS {tk.get('COLUMNS')}")
    cols = [o["keys"] for o in t["objects"] if o["type"] == "COLUMN"]
    need(len(cols) == N_COLUMNS, f"{len(cols)} COLUMN objects")
    by_name = {}
    for c in cols:
        by_name.setdefault(c.get("NAME", ""), []).append(c)

    def col(nm):
        found = by_name.get(nm, [])
        need(len(found) == 1, f"column NAME {nm!r} found {len(found)} times")
        c = found[0]
        start, nbytes = int(c["START_BYTE"]), int(c["BYTES"])
        need(1 <= start and start + nbytes - 1 <= RECORD_BYTES - 2, f"column {nm} out of record")
        return c, slice(start - 1, start - 1 + nbytes)

    rc, rs = col(RESIDUAL_NAME)
    need(rc.get("COLUMN_NUMBER") == "12", f"residual COLUMN_NUMBER {rc.get('COLUMN_NUMBER')}")
    need(rc.get("DATA_TYPE") == "ASCII_REAL", "residual DATA_TYPE")
    need(rc.get("UNIT") == "HERTZ", "residual UNIT")
    need(rc.get("FORMAT") == "F15.6", f"residual FORMAT {rc.get('FORMAT')}")
    need((rs.start + 1, rs.stop - rs.start) == (RESIDUAL_START, RESIDUAL_BYTES),
         f"residual START_BYTE/BYTES {rs.start + 1}/{rs.stop - rs.start} differ from pinned layout")
    for bad in ("MISSING_CONSTANT", "INVALID_CONSTANT", "NULL_CONSTANT"):
        need(bad not in rc, f"residual column unexpectedly declares {bad}={rc.get(bad)}")
    oc, os_ = col(OBSERVED_NAME)
    need(oc.get("FORMAT") == "F17.6" and oc.get("INVALID_CONSTANT") == "-999999999.999999",
         "observed column format/invalid constant")
    pc, ps = col(PREDICTED_NAME)
    need(pc.get("FORMAT") == "F17.6", "predicted column format")
    sc, ss = col(SIGNAL_NAME)
    need(sc.get("INVALID_CONSTANT") == "-0.9999E+01", "signal level invalid constant")
    nc, ns = col(SAMPLE_NAME)
    need(nc.get("FORMAT") == "I5", "sample number format")
    return {"residual": rs, "observed": os_, "predicted": ps, "signal": ss, "sample": ns}


# --------------------------------------------------------------------------
# Table parsing
# --------------------------------------------------------------------------

def parse_table(data: bytes, layout: dict, product: dict) -> tuple[list[float], dict]:
    """Return (kept residual values in row order, stats). Keep rule: every row
    whose observed frequency is valid; rows with the observed-frequency
    INVALID_CONSTANT are dropped (the residual is undefined there)."""
    name = product["product"]
    rows = int(product["file_records"])
    if len(data) != rows * RECORD_BYTES:
        raise RecipeError(f"{name}.tab: {len(data)} bytes != {rows} x {RECORD_BYTES}")
    rsl, osl, psl, ssl, nsl = (layout[k] for k in ("residual", "observed", "predicted", "signal", "sample"))
    values: list[float] = []
    dropped_invalid_obs = 0
    sentinel = 0
    signal_invalid = 0
    lattice = 0
    large = 0
    for i in range(rows):
        rec = data[i * RECORD_BYTES:(i + 1) * RECORD_BYTES]
        if rec[-2:] != b"\r\n":
            raise RecipeError(f"{name}.tab row {i + 1}: record does not end with CRLF")
        if int(rec[nsl]) != (i + 1) % 100000:
            raise RecipeError(f"{name}.tab row {i + 1}: SAMPLE_NUMBER {rec[nsl]!r}")
        field = rec[rsl]
        obs = rec[osl]
        pred = rec[psl]
        if not F156.match(field) or not F176.match(obs) or not F176.match(pred):
            raise RecipeError(f"{name}.tab row {i + 1}: malformed field {field!r} / {obs!r} / {pred!r}")
        if rec[ssl].strip() == b"-0.9999E+01":
            signal_invalid += 1
        dobs = Decimal(obs.decode())
        if dobs == OBSERVED_INVALID:
            dropped_invalid_obs += 1
            continue
        dres = Decimal(field.decode())
        if abs(dobs - Decimal(pred.decode()) - dres) > RESID_TOL:
            raise RecipeError(f"{name}.tab row {i + 1}: residual {dres} != observed {dobs} - predicted {pred.decode().strip()}")
        if dres in SENTINEL_LIKE:
            sentinel += 1
        v = float(field)
        if not (abs(v) <= ABS_LIMIT):
            raise RecipeError(f"{name}.tab row {i + 1}: residual {v} outside +-{ABS_LIMIT}")
        if abs(v) > LARGE_HZ:
            large += 1
        k = round(v * 65536.0)
        if round(k / 65536.0, 6) == v:
            lattice += 1
        values.append(v)
    if sentinel > 1:
        raise RecipeError(f"{name}.tab: {sentinel} residuals equal a fill-like constant; investigate before keeping")
    stats = {
        "rows": rows,
        "kept": len(values),
        "dropped_invalid_observed": dropped_invalid_obs,
        "sentinel_like": sentinel,
        "signal_level_invalid_rows": signal_invalid,
        "large_abs_gt_10khz": large,
        "lattice_2pow16_share": round(lattice / len(values), 6) if values else 0.0,
    }
    return values, stats


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

def load_tsv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def zip_members(zf: zipfile.ZipFile) -> dict:
    """basename -> ZipInfo for regular members under a data/l2/ directory."""
    out: dict = {}
    for info in zf.infolist():
        if info.is_dir():
            continue
        parts = info.filename.replace("\\", "/").split("/")
        if len(parts) >= 3 and parts[-2].lower() == "l2" and parts[-3].lower() == "data":
            base = parts[-1]
            if base in out:
                raise RecipeError(f"zip: duplicate member basename {base}")
            out[base] = info
    return out


def data_root(repo_root: Path, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else repo_root / p


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# --------------------------------------------------------------------------
# validate (download.sh)
# --------------------------------------------------------------------------

def cmd_validate(args) -> int:
    products = [p for p in load_tsv(Path(args.products)) if p["volume"] == args.volume]
    if not products:
        raise RecipeError(f"no pinned products for {args.volume}")
    zpath = Path(args.zip)
    with open(zpath, "rb") as fh:
        if fh.read(4) != b"PK\x03\x04":
            raise RecipeError(f"{zpath}: not a zip (bad magic)")
    with zipfile.ZipFile(zpath) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RecipeError(f"{zpath}: CRC error in member {bad}")
        members = zip_members(zf)
        expected = {p["product"] + ext for p in products for ext in (".lbl", ".tab")}
        data_members = {b for b in members if b.lower().endswith((".lbl", ".tab"))}
        missing = sorted(expected - set(members))
        extra = sorted(data_members - expected)
        if missing or extra:
            names = [i.filename for i in zf.infolist()][:40]
            raise RecipeError(f"{zpath}: missing {missing[:10]} extra {extra[:10]}; first members {names}")
        for p in products:
            layout = check_label(zf.read(members[p["product"] + ".lbl"]).decode("ascii"), p)
            tinfo = members[p["product"] + ".tab"]
            want = int(p["file_records"]) * RECORD_BYTES
            if tinfo.file_size != want:
                raise RecipeError(f"{p['product']}.tab: size {tinfo.file_size} != {want}")
            if args.deep and p["selected"] == "1":
                parse_table(zf.read(tinfo), layout, p)
    print(f"validated {args.volume}: {len(products)} products ({sum(p['selected'] == '1' for p in products)} selected)")
    return 0


# --------------------------------------------------------------------------
# build (build.sh)
# --------------------------------------------------------------------------

def cmd_build(args) -> int:
    repo_root = Path(args.repo_root)
    root = data_root(repo_root, args.data_dir)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    products = load_tsv(Path(args.products))
    selected = [p for p in products if p["selected"] == "1"]
    if args.expect_samples and len(selected) != args.expect_samples:
        raise RecipeError(f"{len(selected)} selected products, expected {args.expect_samples}")
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("*"):
        f.unlink()
    index_rows = []
    sel_rows = []
    zips: dict = {}
    try:
        for p in selected:
            vol = p["volume"]
            if vol not in zips:
                zp = dl / f"{vol}.zip"
                if not zp.is_file():
                    raise RecipeError(f"missing {zp}: run download.sh first")
                zf = zipfile.ZipFile(zp)
                zips[vol] = (zf, zip_members(zf))
            zf, members = zips[vol]
            layout = check_label(zf.read(members[p["product"] + ".lbl"]).decode("ascii"), p)
            tinfo = members[p["product"] + ".tab"]
            values, stats = parse_table(zf.read(tinfo), layout, p)
            if len(values) < 1000:
                raise RecipeError(f"{p['product']}: only {len(values)} kept values")
            blob = struct.pack(f"<{len(values)}d", *values)
            stored = struct.unpack(f"<{len(values)}d", blob)
            fname = p["product"].replace("_l2_v10", "") + ".f64"
            (out_dir / fname).write_bytes(blob)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{fname}"
            digest = sha256_bytes(blob)
            vmin, vmax = min(stored), max(stored)
            distinct = len(set(stored))
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(blob),
                "value_count": len(values),
                "source_volume": vol,
                "source_member": tinfo.filename,
                "source_field": RESIDUAL_NAME,
                "ground_station": p["station"],
                "start_time": p["start_time"],
                "stop_time": p["stop_time"],
                "min": vmin,
                "max": vmax,
                "sha256": digest,
            })
            sel_rows.append([p["product"], vol, p["station"], stats["rows"], stats["kept"],
                             stats["dropped_invalid_observed"], stats["sentinel_like"],
                             stats["signal_level_invalid_rows"], stats["lattice_2pow16_share"],
                             repr(vmin), repr(vmax), distinct, digest])
            print(f"{p['product']}: rows={stats['rows']} kept={stats['kept']} dropped_invalid_obs={stats['dropped_invalid_observed']} "
                  f"sentinel_like={stats['sentinel_like']} sig_invalid={stats['signal_level_invalid_rows']} "
                  f"large_gt_10kHz={stats['large_abs_gt_10khz']} lattice={stats['lattice_2pow16_share']} min={vmin} max={vmax} distinct={distinct}", flush=True)
    finally:
        for zf, _ in zips.values():
            zf.close()
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=False) + "\n")
    with (filt_dir / "selection.tsv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["product", "volume", "station", "rows", "kept", "dropped_invalid_observed",
                    "sentinel_like", "signal_level_invalid_rows", "lattice_2pow16_share",
                    "min", "max", "distinct", "sha256"])
        w.writerows(sel_rows)
    total_v = sum(r["value_count"] for r in index_rows)
    total_b = sum(r["sample_size_bytes"] for r in index_rows)
    print(f"built {len(index_rows)} samples, {total_v} values, {total_b} bytes")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--products", required=True)
    v.add_argument("--volume", required=True)
    v.add_argument("--zip", required=True)
    v.add_argument("--deep", action="store_true", help="also parse every selected table")
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", default=".data")
    b.add_argument("--products", required=True)
    b.add_argument("--expect-samples", type=int, default=0)
    args = ap.parse_args(argv)
    try:
        return cmd_validate(args) if args.cmd == "validate" else cmd_build(args)
    except (RecipeError, zipfile.BadZipFile) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
