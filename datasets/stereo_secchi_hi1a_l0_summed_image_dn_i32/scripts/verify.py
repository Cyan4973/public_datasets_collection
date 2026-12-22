#!/usr/bin/env python3
"""Independently re-derive and check the HI-1A int32 samples.

Does not import hi1fits.py or build.py: it has its own FITS card reader, its own decoder
(array('i') byteswap, plus exact struct arithmetic on every 97th row), byte-compares every
sample, recomputes statistics from the stored int32 and checks the index, the pins, the
download plan and the manifest totals. Missing-value policy is the same as build.py: zero
(BLANK, dropped telemetry block) pixels are kept as source values, but more than 5% zero
pixels (52,428), a zero count different from the header DATAZER, negative values or values
above 30 x 4 x 16383 are fatal.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "stereo_secchi_hi1a_l0_summed_image_dn_i32"
SERIES_ID = "hi1a_summed_image_dn_i32"
SIDE = 1024
NVAL = SIDE * SIDE
ROW_STRIDE = 97
CEIL = 30 * 4 * 16383
MAX_ZEROS = int(0.05 * NVAL)
PROGRAM = "41 128 31 34 37 113 121 7 41 37 120 129 7"


def tsv(path: Path) -> list[dict]:
    rows = [ln.split("\t") for ln in path.read_text(encoding="utf-8").splitlines() if ln and ln[0] != "#"]
    return [dict(zip(rows[0], r)) for r in rows[1:]]


def cards_of(blob: bytes, start: int = 0) -> tuple[dict, int]:
    """Return ({key: raw value text}, offset after the 2880-padded header)."""
    out: dict = {}
    pos = start
    while pos + 80 <= len(blob):
        card = blob[pos : pos + 80].decode("ascii")
        pos += 80
        key = card[:8].strip()
        if key == "END":
            return out, start + -(-(pos - start) // 2880) * 2880
        if card[8:10] == "= " and key not in ("COMMENT", "HISTORY"):
            val = card[10:]
            if val.lstrip().startswith("'"):
                val = val.split("'")[1]
            else:
                val = val.split("/")[0].strip()
            out.setdefault(key, val)
    raise SystemExit("END card missing")


def regime(cards: dict, name: str) -> None:
    want_text = {"SIMPLE": "T", "BITPIX": "32", "NAXIS": "2", "NAXIS1": str(SIDE), "NAXIS2": str(SIDE),
                 "OBSRVTRY": "STEREO_A", "DETECTOR": "HI1", "SEB_PROG": "SERIES", "COMPRSSN": "7",
                 "N_IMAGES": "30", "BLANK": "0", "BUNIT": "DN"}
    for key, want in want_text.items():
        if cards.get(key, "").strip() != want:
            raise SystemExit(f"{name}: {key}={cards.get(key)!r} != {want!r}")
    for key, want in {"BZERO": 0.0, "BSCALE": 1.0, "IPSUM": 2.0, "SUMMED": 2.0, "CCDSUM": 1.0}.items():
        if float(cards[key]) != want:
            raise SystemExit(f"{name}: {key}={cards.get(key)!r} != {want}")
    if not 0 <= int(cards["DATAZER"]) <= MAX_ZEROS or float(cards["NMISSING"]) < 0:
        raise SystemExit(f"{name}: DATAZER={cards['DATAZER']} NMISSING={cards['NMISSING']}")
    if not 1199.0 <= float(cards["EXPTIME"]) <= 1201.0:
        raise SystemExit(f"{name}: EXPTIME={cards['EXPTIME']}")
    prog = cards["IP_00_19"].rjust(60)
    slots = [int(prog[i : i + 3]) for i in range(0, 60, 3)]
    while slots and slots[-1] == 0:
        slots.pop()
    if " ".join(map(str, slots)) != PROGRAM:
        raise SystemExit(f"{name}: IP program {slots}")
    if cards.get("FILENAME", "").strip() != name:
        raise SystemExit(f"{name}: FILENAME={cards.get('FILENAME')!r}")


def decode(raw: bytes) -> bytes:
    """Big-endian FITS int32 -> little-endian int32 (little-endian host enforced in main)."""
    a = array.array("i")
    a.frombytes(raw)
    a.byteswap()
    return a.tobytes()


def main() -> int:
    if sys.byteorder != "little":
        raise SystemExit("big-endian hosts are not supported")
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    manifest = tomllib.loads((args.recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or manifest["dataset_id"] != DATASET_ID or len(manifest["series"]) != 1:
        raise SystemExit("manifest does not declare exactly one series " + SERIES_ID)
    series = series[0]
    pins = tsv(args.recipe / "sources.tsv")
    plan = {r["filename"]: r for r in tsv(root / "downloads" / DATASET_ID / "download_plan.tsv")}
    index = [json.loads(ln) for ln in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if ln]
    by_file = {r["source_file"]: r for r in index}
    if len(by_file) != len(index) or set(by_file) != {p["filename"] for p in pins} or set(plan) != set(by_file):
        raise SystemExit("index / pins / download plan disagree on the file set")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.iterdir()}
    want_names = {Path(r["sample_path"]).name for r in index}
    if on_disk != want_names:
        raise SystemExit(f"sample directory content differs from index: {sorted(on_disk ^ want_names)[:5]}")

    total_bytes = 0
    digests = set()
    years = set()
    for pin in pins:
        name = pin["filename"]
        row = by_file[name]
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                          ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                          ("sample_size_bytes", 4 * NVAL), ("value_count", NVAL)):
            if row.get(key) != want:
                raise SystemExit(f"{name}: index {key}={row.get(key)!r} != {want!r}")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name[:15]}.i32":
            raise SystemExit(f"{name}: unexpected sample_path {row['sample_path']}")
        blob = (root / "downloads" / DATASET_ID / "fits" / name).read_bytes()
        if len(blob) != int(pin["size_bytes"]) or hashlib.sha256(blob).hexdigest() != plan[name]["sha256"]:
            raise SystemExit(f"{name}: source size/sha256 mismatch")
        cards, hend = cards_of(blob)
        if hend != int(pin["header_bytes"]) or hashlib.sha256(blob[:hend]).hexdigest() != pin["header_sha256"]:
            raise SystemExit(f"{name}: header length/hash differs from pin")
        regime(cards, name)
        dend = hend + 4 * NVAL
        xstart = dend + (-(4 * NVAL)) % 2880
        if any(blob[dend:xstart]):
            raise SystemExit(f"{name}: nonzero data padding")
        xcards, xhend = cards_of(blob, xstart)
        tbytes = int(xcards["NAXIS1"]) * int(xcards["NAXIS2"])
        if (xcards.get("XTENSION", "").strip() != "TABLE" or int(xcards["NAXIS2"]) != 30
                or xhend + tbytes + (-tbytes) % 2880 != len(blob)):
            raise SystemExit(f"{name}: trailing HDU layout is not exactly one 30-row ASCII TABLE")
        raw = blob[hend:dend]
        expect = decode(raw)
        stored = (root / row["sample_path"]).read_bytes()
        if stored != expect:
            raise SystemExit(f"{name}: stored sample differs from independent decode")
        for r in range(0, SIDE, ROW_STRIDE):
            seg = raw[r * SIDE * 4 : (r + 1) * SIDE * 4]
            if struct.pack(f"<{SIDE}i", *struct.unpack(f">{SIDE}i", seg)) != stored[r * SIDE * 4 : (r + 1) * SIDE * 4]:
                raise SystemExit(f"{name}: struct cross-check failed at row {r}")
        values = array.array("i")
        values.frombytes(stored)
        counts = collections.Counter(values)
        vmin, vmax = min(counts), max(counts)
        dom_v, dom_c = counts.most_common(1)[0]
        zeros = counts.get(0, 0)
        if zeros > MAX_ZEROS or zeros != int(cards["DATAZER"]) or vmin < 0 or vmax > CEIL:
            raise SystemExit(f"{name}: missing-value/range policy violated (zeros={zeros} "
                             f"DATAZER={cards['DATAZER']} range={vmin}..{vmax})")
        if len(counts) < 4096 or dom_c / NVAL > 0.10 or vmin == vmax:
            raise SystemExit(f"{name}: degenerate frame (distinct={len(counts)} dominant={dom_v}@{dom_c / NVAL:.4f})")
        for key, got in (("min", vmin), ("max", vmax), ("distinct_values", len(counts)), ("dominant_value", dom_v),
                         ("count_0", zeros), ("count_at_max", counts[vmax]), ("count_at_min", counts[vmin])):
            if row[key] != got:
                raise SystemExit(f"{name}: index {key}={row[key]} != recomputed {got}")
        digest = hashlib.sha256(stored).hexdigest()
        if digest != row["sample_sha256"] or digest in digests:
            raise SystemExit(f"{name}: sample sha256 mismatch or duplicate frame")
        digests.add(digest)
        years.add(pin["day"][:4])
        total_bytes += len(stored)
        print(f"ok {name} zeros={zeros} min={vmin} max={vmax} distinct={len(counts)} dominant={dom_v}@{dom_c / NVAL:.5f}")

    if series["sample_count"] != len(index) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                         f"!= realized {len(index)}/{total_bytes}")
    if len(years) < 17:
        raise SystemExit(f"only {len(years)} years covered")
    print(f"verify ok: samples={len(index)} bytes={total_bytes} years={len(years)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
