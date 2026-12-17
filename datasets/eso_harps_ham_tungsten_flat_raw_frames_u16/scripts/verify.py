#!/usr/bin/env python3
"""Independent verification of the HARPS HAM tungsten flat uint16 samples.

Independent of build.py: decompresses each .fits.Z with gzip -dc (build uses the pure-stdlib
LZW decoder), walks the FITS HDUs with its own card reader, decodes each chip by whole-array
big-integer XOR of the sign bit plus array byteswap (build uses byte slicing + translate),
cross-checks every 97th row by struct arithmetic, byte-compares every sample, recomputes
statistics from the stored uint16 values, and checks the index, pins, plan and manifest.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import re
import struct
import subprocess
import sys
import tomllib
from pathlib import Path

DATASET_ID = "eso_harps_ham_tungsten_flat_raw_frames_u16"
SERIES_ID = "harps_tungsten_flat_adu_u16"
W, H = 2148, 4096
CHIP_VALUES = W * H
CHIP_BYTES = 2 * CHIP_VALUES
SAMPLE_BYTES = 2 * CHIP_BYTES
EXPECTED_SAMPLES = 24
# Same thresholds as build.py.
MIN_DISTINCT = 2000
MAX_DOMINANT_FRACTION = 0.08
BIAS_MEDIAN_RANGE = (100, 600)
CHIP_MEDIAN_RANGE = (100, 2000)
MIN_CHIP_P99 = 1500
MAX_SATURATED_FRACTION = 0.001
CARD_RE = re.compile(r"^(HIERARCH (?P<h>[A-Z0-9 _-]+?)\s*=|(?P<k>[A-Z0-9_-]{1,8})\s*=)\s*(?P<v>'(?:[^']|'')*'|[^/]*)")
REGIME_PRIMARY = {
    "ESO DPR TYPE": "LAMP,LAMP,TUN", "ESO TPL ID": "HARPS_ech_cal_tunAB", "ESO INS MODE": "HARPS",
    "ESO DET CHIPS": "2", "ESO DET READ SPEED": "416kHz,1,high", "ESO DET WIN1 BINX": "1",
    "ESO DET WIN1 BINY": "1", "INSTRUME": "HARPS", "NAXIS": "0",
}
REGIME_EXT = {"XTENSION": "IMAGE", "BITPIX": "16", "NAXIS": "2", "NAXIS1": str(W), "NAXIS2": str(H)}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def tsv(path: Path) -> list[dict]:
    lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]
    head = lines[0].split("\t")
    return [dict(zip(head, l.split("\t"))) for l in lines[1:]]


def hdus(blob: bytes) -> list[tuple[dict, int, int]]:
    out, pos = [], 0
    while pos < len(blob):
        cards: dict[str, str] = {}
        done = False
        while not done:
            if pos + 2880 > len(blob):
                fail("truncated FITS header")
            for i in range(36):
                card = blob[pos + 80 * i : pos + 80 * (i + 1)].decode("ascii")
                if card.rstrip() == "END":
                    done = True
                    break
                m = CARD_RE.match(card)
                if m:
                    key = " ".join((m.group("h") or m.group("k")).split())
                    val = m.group("v").strip()
                    cards[key] = val[1:-1].replace("''", "'").rstrip() if val.startswith("'") else val.strip()
            pos += 2880
        nbytes = 0
        if int(cards.get("NAXIS", "0")):
            nbytes = abs(int(cards["BITPIX"])) // 8
            for i in range(1, int(cards["NAXIS"]) + 1):
                nbytes *= int(cards[f"NAXIS{i}"])
        out.append((cards, pos, nbytes))
        pos += -(-nbytes // 2880) * 2880
    if pos != len(blob):
        fail("FITS file does not end at an HDU boundary")
    return out


def decode_chip(raw: bytes) -> bytes:
    x = int.from_bytes(raw, "big") ^ int.from_bytes(b"\x80\x00" * (len(raw) // 2), "big")
    a = array.array("H")
    a.frombytes(x.to_bytes(len(raw), "big"))
    if sys.byteorder == "little":
        a.byteswap()  # big-endian uint16 -> native little-endian
    else:
        fail("big-endian hosts are not supported")
    return a.tobytes()


def q(counts: dict[int, int], n: int, frac: float) -> int:
    t, acc = int(frac * (n - 1)), 0
    for v in sorted(counts):
        acc += counts[v]
        if acc > t:
            return v
    fail("empty histogram")
    return -1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    manifest = tomllib.loads((args.recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    pins = tsv(args.recipe / "sources.tsv")
    plan = {r["dp_id"]: r for r in tsv(root / "downloads" / DATASET_ID / "download_plan.tsv")}
    index_rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    if len(pins) != EXPECTED_SAMPLES or len(index_rows) != EXPECTED_SAMPLES:
        fail(f"expected {EXPECTED_SAMPLES} pins and index rows, got {len(pins)} / {len(index_rows)}")
    by_dp = {r["dp_id"]: r for r in index_rows}
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in index_rows):
        fail("sample directory content differs from the index")

    total = 0
    hashes = set()
    years = collections.Counter()
    for pin in pins:
        dp = pin["dp_id"]
        row = by_dp.get(dp) or fail(f"{dp} missing from index")
        zpath = root / "downloads" / DATASET_ID / "raw" / f"{dp}.fits.Z"
        zblob = zpath.read_bytes()
        if len(zblob) != int(pin["size_bytes"]) or hashlib.sha256(zblob).hexdigest() != plan[dp]["sha256"]:
            fail(f"{dp}: source size/hash mismatch")
        if hashlib.sha256(zblob[: int(pin["prefix_bytes"])]).hexdigest() != pin["prefix_sha256"]:
            fail(f"{dp}: source prefix differs from pin")
        fits = subprocess.run(["gzip", "-dc"], input=zblob, capture_output=True, check=True).stdout
        del zblob
        if hashlib.sha256(fits).hexdigest() != row["fits_sha256"]:
            fail(f"{dp}: gzip -dc output differs from the build's LZW decode")
        hs = hdus(fits)
        if len(hs) != 3:
            fail(f"{dp}: {len(hs)} HDUs, want 3")
        prim = hs[0][0]
        for k, v in REGIME_PRIMARY.items():
            if prim.get(k) != v:
                fail(f"{dp}: primary {k}={prim.get(k)!r} want {v!r}")
        if not 24.99 <= float(prim["EXPTIME"]) <= 25.0:
            fail(f"{dp}: EXPTIME {prim['EXPTIME']}")
        expected = bytearray()
        for idx, (cards, off, nbytes) in enumerate(hs[1:], start=1):
            for k, v in REGIME_EXT.items():
                if cards.get(k) != v:
                    fail(f"{dp}: ext{idx} {k}={cards.get(k)!r} want {v!r}")
            if float(cards["BZERO"]) != 32768.0 or float(cards["BSCALE"]) != 1.0:
                fail(f"{dp}: ext{idx} BZERO/BSCALE")
            if cards.get(f"ESO DET CHIP{idx} INDEX") != str(idx):
                fail(f"{dp}: ext{idx} is not detector chip {idx}")
            raw = fits[off : off + nbytes]
            chip = decode_chip(raw)
            for r in range(0, H, 97):  # struct arithmetic cross-check
                be = struct.unpack(f">{W}h", raw[2 * W * r : 2 * W * (r + 1)])
                le = struct.unpack(f"<{W}H", chip[2 * W * r : 2 * W * (r + 1)])
                if any(a + 32768 != b for a, b in zip(be, le)):
                    fail(f"{dp}: ext{idx} row {r} struct decode mismatch")
            expected += chip
        del fits
        spath = root / row["sample_path"]
        sample = spath.read_bytes()
        if len(sample) != SAMPLE_BYTES or sample != expected:
            fail(f"{dp}: sample bytes differ from the independent decode")
        sha = hashlib.sha256(sample).hexdigest()
        if sha != row["sample_sha256"] or sha in hashes:
            fail(f"{dp}: sample hash mismatch or duplicate")
        hashes.add(sha)
        if row["sample_size_bytes"] != SAMPLE_BYTES or row["value_count"] != 2 * CHIP_VALUES:
            fail(f"{dp}: index size fields wrong")
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row.get(key) != want:
                fail(f"{dp}: index {key}={row.get(key)!r}")
        view = memoryview(sample).cast("H")
        for ci in (0, 1):
            cv = view[ci * CHIP_VALUES : (ci + 1) * CHIP_VALUES]
            counts = collections.Counter(cv)
            border = collections.Counter()
            for r in range(0, H, 16):
                border.update(cv[r * W : r * W + 50])
                border.update(cv[r * W + W - 50 : (r + 1) * W])
            med, p99 = q(counts, CHIP_VALUES, 0.5), q(counts, CHIP_VALUES, 0.99)
            bmed = q(border, sum(border.values()), 0.5)
            dom = counts.most_common(1)[0][1] / CHIP_VALUES
            ic = row["chips"][ci]
            if (ic["median"], ic["p99"], ic["min"], ic["max"], ic["distinct_values"], ic["border_median"]) != (
                    med, p99, min(counts), max(counts), len(counts), bmed):
                fail(f"{dp}: chip{ci + 1} index statistics differ from recomputation")
            if not (BIAS_MEDIAN_RANGE[0] <= bmed <= BIAS_MEDIAN_RANGE[1] and CHIP_MEDIAN_RANGE[0] <= med <= CHIP_MEDIAN_RANGE[1]
                    and p99 >= MIN_CHIP_P99 and len(counts) >= MIN_DISTINCT and dom <= MAX_DOMINANT_FRACTION
                    and counts.get(65535, 0) <= MAX_SATURATED_FRACTION * CHIP_VALUES):
                fail(f"{dp}: chip{ci + 1} degenerate/off-regime (bias {bmed}, median {med}, p99 {p99}, distinct {len(counts)}, dominant {dom:.4f})")
        if row["min"] != min(view) or row["max"] != max(view):
            fail(f"{dp}: index min/max differ from stored values")
        years[pin["target_day"][:4]] += 1
        total += len(sample)
        print(f"ok {dp} chip medians {row['chips'][0]['median']}/{row['chips'][1]['median']} p99 {row['chips'][0]['p99']}/{row['chips'][1]['p99']}")

    s = series[0]
    if s["sample_count"] != len(index_rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(index_rows)}/{total}")
    if len(years) != 5:
        fail(f"expected 5 calendar years 2018-2022, got {dict(years)}")
    print(f"verify ok: samples={len(index_rows)} bytes={total} values={total // 2} years={dict(sorted(years.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
