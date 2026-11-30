#!/usr/bin/env python3
"""Independently re-derive and check the COR2-A uint16 samples.

Does not import sccfits.py or build.py: it has its own FITS card reader, its own decoder
(array('h') byteswap + modular offset, plus exact struct arithmetic on every 113th row),
byte-compares every sample, recomputes statistics from the stored uint16 and checks the
index, the pins, the download plan and the manifest totals. Missing-value policy is the
same as build.py: zero (BLANK) pixels, odd values (off the DIV2CORR even lattice) or
values outside 1900..16383 are fatal.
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

DATASET_ID = "stereo_secchi_cor2a_l0_coronagraph_frames_u16"
SERIES_ID = "cor2a_total_brightness_dn_u16"
SIDE = 2048
NVAL = SIDE * SIDE
ROW_STRIDE = 113


def tsv(path: Path) -> list[dict]:
    rows = [ln.split("\t") for ln in path.read_text(encoding="utf-8").splitlines() if ln and ln[0] != "#"]
    return [dict(zip(rows[0], r)) for r in rows[1:]]


def cards_of(blob: bytes, start: int = 0) -> tuple[dict, int, list[str]]:
    """Return ({key: raw value text}, offset after padded header, comment texts)."""
    out: dict = {}
    notes: list[str] = []
    pos = start
    while pos + 80 <= len(blob):
        card = blob[pos : pos + 80].decode("ascii")
        pos += 80
        key = card[:8].strip()
        if key == "END":
            return out, start + -(-(pos - start) // 2880) * 2880, notes
        if key in ("COMMENT", "HISTORY"):
            notes.append(card[8:].strip())
        elif card[8:10] == "= ":
            val = card[10:]
            if val.lstrip().startswith("'"):
                val = val.split("'")[1].strip()
            else:
                val = val.split("/")[0].strip()
            out.setdefault(key, val)
    raise SystemExit("END card missing")


def fnum(cards: dict, key: str) -> float:
    return float(cards[key])


def regime(cards: dict, name: str) -> None:
    want_text = {"SIMPLE": "T", "BITPIX": "16", "NAXIS": "2", "NAXIS1": str(SIDE), "NAXIS2": str(SIDE),
                 "OBSRVTRY": "STEREO_A", "DETECTOR": "COR2", "SEB_PROG": "DOUBLE", "COMPRSSN": "93",
                 "NMISSING": "0", "DATAZER": "0", "DIV2CORR": "T", "N_IMAGES": "3", "BUNIT": "DN"}
    for key, want in want_text.items():
        if cards.get(key) != want:
            raise SystemExit(f"{name}: {key}={cards.get(key)!r} != {want!r}")
    for key, want in {"BZERO": 32768.0, "BSCALE": 1.0, "POLAR": 1001.0, "SUMMED": 1.0, "IPSUM": 1.0}.items():
        if fnum(cards, key) != want:
            raise SystemExit(f"{name}: {key}={cards.get(key)!r} != {want}")
    prog = [int(cards[f"IP_PROG{i}"]) for i in range(10) if f"IP_PROG{i}" in cards]
    prog = [p for p in prog if p not in (0, 60)]
    if prog != [41, 61, 62, 71, 72, 76, 130, 93]:
        raise SystemExit(f"{name}: IP program {prog}")
    if cards.get("FILENAME") != name:
        raise SystemExit(f"{name}: FILENAME={cards.get('FILENAME')!r}")


def decode(raw: bytes) -> bytes:
    a = array.array("h")
    a.frombytes(raw)
    if sys.byteorder == "little":
        a.byteswap()
    u = array.array("H", ((v + 32768) & 0xFFFF for v in a))
    if sys.byteorder != "little":
        u.byteswap()
    return u.tobytes()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    manifest = tomllib.loads((args.recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or manifest["dataset_id"] != DATASET_ID:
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
    if on_disk != {Path(r["sample_path"]).name for r in index}:
        raise SystemExit(f"sample directory content differs from index: {sorted(on_disk ^ {Path(r['sample_path']).name for r in index})[:5]}")

    total_bytes = 0
    digests = set()
    years = set()
    for pin in pins:
        name = pin["filename"]
        row = by_file[name]
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2),
                          ("sample_size_bytes", 2 * NVAL), ("value_count", NVAL)):
            if row.get(key) != want:
                raise SystemExit(f"{name}: index {key}={row.get(key)!r} != {want!r}")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name[:15]}.u16":
            raise SystemExit(f"{name}: unexpected sample_path {row['sample_path']}")
        blob = (root / "downloads" / DATASET_ID / "fits" / name).read_bytes()
        if len(blob) != int(pin["size_bytes"]) or hashlib.sha256(blob).hexdigest() != plan[name]["sha256"]:
            raise SystemExit(f"{name}: source size/sha256 mismatch")
        cards, hend, notes = cards_of(blob)
        if hend != int(pin["header_bytes"]) or hashlib.sha256(blob[:hend]).hexdigest() != pin["header_sha256"]:
            raise SystemExit(f"{name}: header length/hash differs from pin")
        regime(cards, name)
        dend = hend + 2 * NVAL
        xstart = dend + (-(2 * NVAL)) % 2880
        if any(blob[dend:xstart]):
            raise SystemExit(f"{name}: nonzero data padding")
        xcards, xhend, _ = cards_of(blob, xstart)
        tbytes = int(xcards["NAXIS1"]) * int(xcards["NAXIS2"])
        if xcards.get("XTENSION") != "TABLE" or xhend + tbytes + (-tbytes) % 2880 != len(blob):
            raise SystemExit(f"{name}: trailing HDU layout is not exactly one ASCII TABLE")
        raw = blob[hend:dend]
        expect = decode(raw)
        stored = (root / row["sample_path"]).read_bytes()
        if stored != expect:
            raise SystemExit(f"{name}: stored sample differs from independent decode")
        for r in range(0, SIDE, ROW_STRIDE):
            seg = raw[r * SIDE * 2 : (r + 1) * SIDE * 2]
            vals = [v + 32768 for v in struct.unpack(f">{SIDE}h", seg)]
            if struct.pack(f"<{SIDE}H", *vals) != stored[r * SIDE * 2 : (r + 1) * SIDE * 2]:
                raise SystemExit(f"{name}: struct cross-check failed at row {r}")
        values = array.array("H")
        values.frombytes(stored)
        if sys.byteorder != "little":
            values.byteswap()
        counts = collections.Counter(values)
        vmin, vmax = min(counts), max(counts)
        dom_v, dom_c = counts.most_common(1)[0]
        odd = sum(c for v, c in counts.items() if v & 1)
        if counts.get(0) or odd or vmin < 1900 or vmax > 16383:
            raise SystemExit(f"{name}: missing-value/lattice policy violated (zeros={counts.get(0, 0)} odd={odd} range={vmin}..{vmax})")
        if len(counts) < 256 or dom_c / NVAL > 0.25 or vmin == vmax:
            raise SystemExit(f"{name}: degenerate frame (distinct={len(counts)} dominant={dom_v}@{dom_c / NVAL:.4f})")
        for key, got in (("min", vmin), ("max", vmax), ("distinct_values", len(counts)), ("dominant_value", dom_v),
                         ("odd_count", odd), ("count_0", 0)):
            if row[key] != got:
                raise SystemExit(f"{name}: index {key}={row[key]} != recomputed {got}")
        digest = hashlib.sha256(stored).hexdigest()
        if digest != row["sample_sha256"] or digest in digests:
            raise SystemExit(f"{name}: sample sha256 mismatch or duplicate frame")
        digests.add(digest)
        years.add(pin["day"][:4])
        total_bytes += len(stored)
        print(f"ok {name} min={vmin} max={vmax} distinct={len(counts)} dominant={dom_v}@{dom_c / NVAL:.4f}")

    if series["sample_count"] != len(index) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                         f"!= realized {len(index)}/{total_bytes}")
    if len(years) < 15:
        raise SystemExit(f"only {len(years)} years covered")
    print(f"verify ok: samples={len(index)} bytes={total_bytes} years={len(years)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
