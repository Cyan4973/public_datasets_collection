#!/usr/bin/env python3
"""Independent verifier for mast_kepler_ffi_orig_raw_counts_i32.

Does not import kffi.py. Re-parses every downloaded HDU piece with its own
FITS card reader, decodes the image row by row with struct ('>1132i'),
re-encodes little-endian and compares it with the built sample byte for
byte. Recomputes statistics, checks index fields, manifest totals, the
download inventory, the missing-value policy and degeneracy rules, and
reports per-sample width usage (max, fraction of values >= 2^24).
Selection independence: no module-3 channel, SKYGROUP re-read from every
channel header (must match selection and index), every one of the 84
SKYGROUPs exactly once (a skygroup lands on the same pixel orientation in every
season, so a repeat would be a near pixel-aligned re-exposure), and the header
WCS reference points (CRVAL1/CRVAL2) of every pair of samples must be at least
0.5 degree apart on the sky (an output channel spans about 1.2 x 1.1 degrees).
The download inventory must list exactly the selected pieces.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import math
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "mast_kepler_ffi_orig_raw_counts_i32"
SERIES_ID = "kepler_ffi_orig_raw_counts_i32"
W, H = 1132, 1070
N = W * H
HEADER = 11520
PIECE = HEADER + N * 4
MODULES = [2, 3, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 22, 23, 24]
MIN_SKY_SEPARATION_DEG = 0.5


def separation_deg(ra1: float, de1: float, ra2: float, de2: float) -> float:
    r1, d1, r2, d2 = map(math.radians, (ra1, de1, ra2, de2))
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(r1 - r2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def cards(raw: bytes) -> dict:
    out = {}
    for i in range(0, len(raw), 80):
        c = raw[i:i + 80].decode("ascii")
        if c.startswith("END") and c[3:].strip() == "":
            out["__end__"] = i + 80
            return out
        if c[8:10] == "= ":
            v = c[10:].strip()
            if v.startswith("'"):
                v = v[1:v.index("'", 1)].strip()
            else:
                v = v.split("/")[0].strip()
            out.setdefault(c[:8].strip(), v)
    raise SystemExit("no END card")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("recipe-dir", "data-root"):
        ap.add_argument(f"--{k}", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    root = Path(a.data_root)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    series = series[0]
    dl = root / "downloads" / DATASET_ID
    sel_lines = (recipe / "selection.tsv").read_text().splitlines()
    head = sel_lines[0].split("\t")
    selection = [dict(zip(head, l.split("\t"))) for l in sel_lines[1:] if l.strip()]
    inventory = {}
    for line in (dl / "download_inventory.tsv").read_text().splitlines()[1:]:
        p = line.split("\t")
        inventory[p[0]] = p
    index = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(index) != len(selection):
        fail(f"index rows {len(index)} != selection rows {len(selection)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if len(on_disk) != len(selection):
        fail(f"{len(on_disk)} sample files on disk, expected {len(selection)}")

    # Selection-level independence rules (before touching pixels).
    pairs = [(int(s["season"]), int(s["channel"])) for s in selection]
    dup = [p for p in set(pairs) if pairs.count(p) > 1]
    if dup:
        fail(f"(season, channel) pairs repeat: {sorted(dup)}")
    dead = [s for s in selection if int(s["channel"]) in (5, 6, 7, 8)]
    if dead:
        fail(f"module-3 channels selected: {[(d['stem'], d['channel']) for d in dead]}")
    by_skygroup: dict[int, list[int]] = {}
    sky_ref: list[tuple[float, float]] = []

    row_fmt = struct.Struct(f">{W}i")
    out_fmt = struct.Struct(f"<{W}i")
    total_bytes = 0
    hashes = set()
    gmax = 0
    g24 = 0
    gtop = 0
    print("sample\tquarter\tchannel\tmin\tmedian\tmax\tdistinct\tfrac_ge_2^24")
    for i, (sel, rec) in enumerate(zip(selection, index)):
        q, ch = int(sel["quarter"]), int(sel["channel"])
        name = f"{sel['stem']}_ch{ch:02d}.hdu"
        piece = (dl / "hdu" / name).read_bytes()
        if len(piece) != PIECE:
            fail(f"{name}: {len(piece)} bytes")
        if hashlib.sha256(piece).hexdigest() != inventory.get(name, [None] * 3)[2]:
            fail(f"{name}: sha256 differs from download inventory")
        prim = cards((dl / "hdu" / f"{sel['stem']}.primary").read_bytes())
        if prim.get("DATATYPE") != "ffi" or prim.get("NUM_FFI") != "270" or int(prim.get("QUARTER", -1)) != q:
            fail(f"{sel['stem']}: primary header mismatch")
        hdr = cards(piece[:HEADER])
        if hdr["__end__"] > HEADER:
            fail(f"{name}: header overruns 4 blocks")
        expect = {"XTENSION": "IMAGE", "BITPIX": "32", "NAXIS1": str(W), "NAXIS2": str(H), "EXTNAME": "CHANNEL",
                  "CHANNEL": str(ch), "MODULE": str(MODULES[(ch - 1) // 4]), "OUTPUT": str((ch - 1) % 4 + 1),
                  "NUM_FRM": "270"}
        for k, v in expect.items():
            if hdr.get(k) != v:
                fail(f"{name}: {k}={hdr.get(k)!r} expected {v!r}")
        if any(k in hdr for k in ("BZERO", "BSCALE", "BLANK")):
            fail(f"{name}: scaling/blank keyword present")
        skygroup = int(hdr["SKYGROUP"])
        if skygroup != int(sel["skygroup"]) or rec.get("skygroup") != skygroup:
            fail(f"{name}: header SKYGROUP {skygroup} vs selection {sel['skygroup']} vs index {rec.get('skygroup')}")
        by_skygroup.setdefault(skygroup, []).append(i)
        if not hdr.get("CTYPE1", "").startswith("RA---TAN"):
            fail(f"{name}: unexpected CTYPE1 {hdr.get('CTYPE1')!r}")
        sky_ref.append((float(hdr["CRVAL1"]), float(hdr["CRVAL2"])))
        sample_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sel['stem']}_q{q:02d}_ch{ch:02d}.bin"
        if rec["sample_path"] != sample_rel:
            fail(f"index sample_path {rec['sample_path']} != {sample_rel}")
        sample = (root / sample_rel).read_bytes()
        expected = bytearray()
        counts: dict[int, int] = {}
        lo, hi, n24, nonpos, ntop = 1 << 40, -(1 << 40), 0, 0, 0
        for r in range(H):
            vals = row_fmt.unpack_from(piece, HEADER + r * W * 4)
            expected += out_fmt.pack(*vals)
            for v in vals:
                counts[v] = counts.get(v, 0) + 1
            rlo, rhi = min(vals), max(vals)
            lo = min(lo, rlo)
            hi = max(hi, rhi)
            if rhi >= 1 << 24:
                n24 += sum(1 for v in vals if v >= 1 << 24)
            if rlo <= 0:
                nonpos += sum(1 for v in vals if v <= 0)
        if bytes(expected) != sample:
            fail(f"{sample_rel}: bytes differ from independent decode")
        # Missing-value / degeneracy policy (same as build).
        if lo < 0:
            fail(f"{sample_rel}: negative raw count {lo}")
        if nonpos > N // 100:
            fail(f"{sample_rel}: {nonpos} zero values (>1%)")
        if len(counts) < 1000 or lo == hi:
            fail(f"{sample_rel}: degenerate, {len(counts)} distinct values")
        if hi < 1 << 17:
            fail(f"{sample_rel}: hollow, max {hi}")
        if max(counts.values()) >= 0.8 * N:
            fail(f"{sample_rel}: one value fills >=80% of the image")
        acc, median = 0, None
        for v in sorted(counts):
            acc += counts[v]
            if acc >= N // 2:
                median = v
                break
        sha = hashlib.sha256(sample).hexdigest()
        if sha in hashes:
            fail(f"{sample_rel}: duplicate sample content")
        hashes.add(sha)
        checks = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                  "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(sample),
                  "value_count": N, "quarter": q, "channel": ch, "min": lo, "max": hi,
                  "distinct_values": len(counts), "nonpositive_values": nonpos,
                  "fraction_ge_2p24": round(n24 / N, 8), "sha256": sha}
        for k, v in checks.items():
            if rec.get(k) != v:
                fail(f"{sample_rel}: index {k}={rec.get(k)!r}, recomputed {v!r}")
        if len(sample) != N * 4:
            fail(f"{sample_rel}: size {len(sample)}")
        total_bytes += len(sample)
        gmax = max(gmax, hi)
        g24 += n24
        gtop += sum(c for v, c in counts.items() if v >= 1 << 24)
        print(f"{Path(sample_rel).name}\tQ{q}\t{ch}\t{lo}\t{median}\t{hi}\t{len(counts)}\t{n24 / N:.6f}")
    if series["sample_count"] != len(index):
        fail(f"manifest sample_count {series['sample_count']} != {len(index)}")
    if series["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary bytes exceed 1 GB cap")
    quarters = {int(s["quarter"]) for s in selection}
    channels = {int(s["channel"]) for s in selection}
    repeated = {g: v for g, v in by_skygroup.items() if len(v) > 1}
    if repeated:
        fail(f"SKYGROUPs repeated: {sorted(repeated)}")
    if sorted(by_skygroup) != list(range(1, 85)):
        fail(f"SKYGROUPs cover {len(by_skygroup)} of 84")
    min_sep, min_pair = 360.0, None
    for a, b in itertools.combinations(range(len(sky_ref)), 2):
        sep = separation_deg(*sky_ref[a], *sky_ref[b])
        if sep < min_sep:
            min_sep, min_pair = sep, (a, b)
    if min_sep < MIN_SKY_SEPARATION_DEG:
        a, b = min_pair
        fail(f"samples {a} and {b} WCS reference points only {min_sep:.4f} deg apart (same sky)")
    expected_pieces = {f"{s['stem']}_ch{int(s['channel']):02d}.hdu" for s in selection}
    if set(inventory) != expected_pieces:
        fail(f"download inventory lists {len(inventory)} pieces, {len(set(inventory) ^ expected_pieces)} differ "
             f"from the selection (re-run download.sh to prune and re-inventory)")
    print(f"verified samples={len(index)} bytes={total_bytes} quarters={sorted(quarters)} "
          f"distinct channels={len(channels)} distinct (season,channel)={len(set(pairs))}")
    sa, sb = (selection[k] for k in min_pair)
    print(f"independence: distinct skygroups={len(by_skygroup)} of 84 (each once), minimum pairwise WCS "
          f"separation={min_sep:.3f} deg (Q{sa['quarter']} ch{sa['channel']} vs Q{sb['quarter']} ch{sb['channel']})")
    print(f"width use: global max={gmax} (2^{gmax.bit_length() - 1} <= max < 2^{gmax.bit_length()}), "
          f"values >= 2^24: {g24} of {len(index) * N} ({g24 / (len(index) * N):.3e})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
