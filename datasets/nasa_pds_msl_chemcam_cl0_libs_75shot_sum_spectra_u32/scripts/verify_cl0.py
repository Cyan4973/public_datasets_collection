#!/usr/bin/env python3
"""Independent verifier for nasa_pds_msl_chemcam_cl0_libs_75shot_sum_spectra_u32.

Does not import cl0.py. Re-parses each candidate product's attached ODL label
with a line-oriented OBJECT/GROUP tree parser, locates the header and spectrum
containers from the tree, checks the binary CCAM_LIBS_HEADER, decodes the
spectrum with array('I') + byteswap, re-applies the same configuration and
signal rules and the same per-slot priority selection, and byte-compares the
result with the emitted samples. Also checks index fields and manifest totals.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_msl_chemcam_cl0_libs_75shot_sum_spectra_u32"
SERIES_ID = "chemcam_cl0_passive_75exp_sum_spectra_u32"
PIXELS = 6444
SUM_MAX = 75 * 16383
SIGNAL_MIN_MAX = 200_000
MIN_DISTINCT = 1000

WANT_TOP = {
    "RECORD_BYTES": "2056", "DATA_SET_ID": '"MSL-M-CHEMCAM-LIBS-2-EDR-V1.0"', "INSTRUMENT_ID": '"CHEMCAM_LIBS"',
    "INSTRUMENT_VERSION_ID": '"FM"', "APPLICATION_PROCESS_ID": "140", "APPLICATION_PROCESS_NAME": '"CcamSpectra"',
    "PRODUCT_COMPLETION_STATUS": '"COMPLETE_CHECKSUM_PASS"', "INSTRUMENT_MODE_ID": '"SPECTRAL_DATA"',
    "LASER_MODE": '"NO"', "DARK_SPECTRA_MODE": '"PRE_ONLY"', "INSTRUMENT_FOCUS_MODE": '"NO_FOCUS"',
    "N_SHOTS": "75", "N_SHOTS_2_AVG": "75", "N_SHOTS_2_IGNORE": "0", "GAIN_NUMBER": "0", "SPEC_IMAGE_TYPE": "3",
}


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


class Skip(Exception):
    pass


KEY_RE = re.compile(r"^\s*([A-Z^][A-Z0-9_:^]*)\s*=\s*(.*?)\s*$")


def parse_odl(raw: bytes):
    """Return (keywords outside OBJECTs incl. GROUP members, [(path, keywords)] per OBJECT)."""
    end = raw.find(b"\r\nEND\r\n")
    if not raw.startswith(b"ODL_VERSION_ID") or end < 0:
        raise Skip("not an attached ODL label")
    top, objects, stack, last = {}, [], [], None
    for line in raw[:end].decode("latin-1").split("\r\n"):
        if not line.strip() or line.strip().startswith("/*"):
            continue
        m = KEY_RE.match(line)
        if not m:  # continuation of a multi-line value
            if last is None:
                raise Skip(f"orphan label line {line!r}")
            last[0][last[1]] += " " + line.strip()
            continue
        k, v = m.groups()
        if k in ("OBJECT", "GROUP"):
            stack.append((k, v, {}))
            last = None
        elif k in ("END_OBJECT", "END_GROUP"):
            kind, name, kws = stack.pop()
            if kind != k[4:] or name != v:
                raise Skip(f"mismatched {k} = {v}")
            if kind == "OBJECT":
                objects.append(([n for _, n, _ in stack] + [name], kws))
            last = None
        else:
            in_object = any(kind == "OBJECT" for kind, _, _ in stack)
            target = stack[-1][2] if in_object else top
            if not in_object and k in target:
                target = {}  # repeated group keyword: keep the first occurrence
            target[k] = v
            last = (target, k)
    if stack:
        raise Skip("unbalanced OBJECT/GROUP in label")
    return top, objects


def derive(raw: bytes, md5: str, product: str):
    """Return the decoded uint32 spectrum (array) or raise Skip."""
    if hashlib.md5(raw).hexdigest() != md5:
        fail(f"{product}: MD5 differs from pinned volume-manifest value")
    top, objects = parse_odl(raw)
    expect = int(top["FILE_RECORDS"]) * 2056
    if not (len(raw) == expect or (len(raw) == expect + 1 and raw[-1] == 0x0A)):  # one stray trailing LF in the archive
        fail(f"{product}: size != FILE_RECORDS*2056")
    if top.get("PRODUCT_ID", "").strip('"').lower() != product:
        fail(f"{product}: PRODUCT_ID mismatch")
    for k, v in WANT_TOP.items():
        if top.get(k) != v:
            raise Skip(f"label {k}={top.get(k)!r}")
    if int(top["^CCAM_LIBS_TABLE"]) != int(top["LABEL_RECORDS"]) + 1:
        raise Skip("table pointer")
    tables = [kw for path, kw in objects if path == ["CCAM_LIBS_TABLE"]]
    if len(tables) != 1 or tables[0].get("ROWS") != "1":
        raise Skip("CCAM_LIBS_TABLE")
    conts = {kw.get("NAME"): kw for path, kw in objects if path == ["CCAM_LIBS_TABLE", "CONTAINER"]}
    cols = [kw for path, kw in objects if path == ["CCAM_LIBS_TABLE", "CONTAINER", "COLUMN"]
            and kw.get("NAME") == '"CCAM_LIBS_SPECTRUM"']
    hdr_c, dat_c = conts.get('"CCAM_LIBS_HEADER"'), conts.get('"CCAM_LIBS_DATA_CONTAINER"')
    if hdr_c is None or dat_c is None or len(cols) != 1:
        raise Skip("missing header/data container")
    col = cols[0]
    if (col["DATA_TYPE"], col["ITEMS"], col["ITEM_BYTES"], col["START_BYTE"]) != ("MSB_UNSIGNED_INTEGER", str(PIXELS), "4", "1"):
        raise Skip("spectrum column is not 6444 x MSB uint32")
    if dat_c["REPETITIONS"] != "1" or int(dat_c["BYTES"]) != PIXELS * 4 or hdr_c["BYTES"] != "32":
        raise Skip("container sizes")
    table0 = (int(top["^CCAM_LIBS_TABLE"]) - 1) * 2056
    h0 = table0 + int(hdr_c["START_BYTE"]) - 1
    d0 = table0 + int(dat_c["START_BYTE"]) - 1
    if d0 != h0 + 32:
        raise Skip("header not adjacent to data container")
    h = raw[h0:h0 + 32]
    words = array.array("I")
    words.frombytes(h[0:12] + h[16:28])
    if sys.byteorder == "little":
        words.byteswap()
    bc0, _rce, bc2, dpbc, sstart, send = words.tolist()
    if (bc0, bc2, dpbc, h[12], h[14], h[28], h[29], h[30]) != (25808, 25796, 25792, 0xDD, 3, 75, 75, 0):
        raise Skip("binary header is not a 75/75/0 SPECTYPE 3 LIBS-spectra header")
    if send <= sstart:
        raise Skip("SEND <= SSTART")
    a = array.array("I")
    if a.itemsize != 4:
        fail("platform array('I') is not 4 bytes")
    a.frombytes(raw[d0:d0 + PIXELS * 4])
    if len(a) != PIXELS:
        raise Skip("truncated spectrum")
    if sys.byteorder == "little":
        a.byteswap()
    vmax = max(a)
    if vmax > SUM_MAX or len(set(a)) < MIN_DISTINCT or vmax < SIGNAL_MIN_MAX:
        raise Skip("signal rule")
    return a


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--data-root", required=True)
    a = p.parse_args()
    recipe, root = Path(a.recipe_dir), Path(a.data_root)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if manifest["dataset_id"] != DATASET_ID or len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest identity")
    series = series[0]
    rows = list(csv.DictReader(open(recipe / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    slots = {}
    for r in rows:
        slots.setdefault(int(r["slot"]), []).append(r)
    ddir = root / "downloads" / DATASET_ID
    index = [json.loads(x) for x in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    by_slot = {rec["slot"]: rec for rec in index}
    if len(by_slot) != len(index):
        fail("duplicate slot in index")
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.glob("*.bin"))
    expect, hashes = [], set()
    total_bytes = total_vals = above = 0
    for slot in sorted(slots):
        chosen = None
        for r in sorted(slots[slot], key=lambda r: int(r["priority"])):
            raw = (ddir / r["dat_filename"]).read_bytes()
            try:
                chosen = (r, derive(raw, r["md5"], r["product"]))
                break
            except Skip:
                continue
        rec = by_slot.get(slot)
        if chosen is None:
            if rec is not None:
                fail(f"slot {slot}: emitted but no candidate passes the rules")
            continue
        r, vals = chosen
        if rec is None:
            fail(f"slot {slot}: {r['product']} passes the rules but is missing from the index")
        name = f"{slot:04d}_sol{int(r['sol']):05d}_h{r['half']}_{r['product']}.bin"
        le = array.array("I", vals)
        if sys.byteorder != "little":
            le.byteswap()
        payload = le.tobytes()
        if (sdir / name).read_bytes() != payload:
            fail(f"{name}: sample bytes differ from independent decode")
        lo, hi = min(vals), max(vals)
        if lo == hi:
            fail(f"{name}: constant sample")
        checks = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                  "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(payload),
                  "value_count": PIXELS, "shape": [PIXELS], "min": lo, "max": hi, "product_id": r["product"],
                  "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}", "priority": int(r["priority"]),
                  "distinct_values": len(set(vals)), "sha256": hashlib.sha256(payload).hexdigest()}
        for k, v in checks.items():
            if rec.get(k) != v:
                fail(f"{name}: index {k}={rec.get(k)!r} expected {v!r}")
        if checks["sha256"] in hashes:
            fail(f"{name}: duplicate sample payload")
        hashes.add(checks["sha256"])
        expect.append(name)
        total_bytes += len(payload)
        total_vals += PIXELS
        above += sum(1 for v in vals if v > 65535)
    if on_disk != sorted(expect) or len(index) != len(expect):
        fail(f"sample set mismatch: disk={len(on_disk)} expected={len(expect)} index={len(index)}")
    if len(expect) < 20 or above == 0:
        fail("degenerate output (too few samples or no value above the uint16 range)")
    if series["sample_count"] != len(expect) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized "
             f"{len(expect)}/{total_bytes}")
    print(f"verify ok samples={len(expect)} slots={len(slots)} values={total_vals} bytes={total_bytes} "
          f"fraction_above_u16={above / total_vals:.4f}")


if __name__ == "__main__":
    main()
