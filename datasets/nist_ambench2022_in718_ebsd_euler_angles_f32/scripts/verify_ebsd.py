#!/usr/bin/env python3
"""Independently re-derive and check the AM Bench 2022 EBSD float32 samples.

Does not import the build script. For every pinned section it re-checks the
local .ctf size and sha256, re-reads the file as text with its own parser
(whole-file split, column positions looked up by name), checks the 750 x 750
row-major scan order (EMsoft 5.0 labels row 0 as (0, 0) and row k >= 1 as
((k - 1) % 750 + 1, (k - 1) // 750); that exact label sequence is required),
and for every emitted value checks that

  * the stored float32 equals the float32 nearest to the source decimal
    (byte comparison with the sample file),
  * the source decimal has at most 3 (Euler) / 5 (MAD) fractional digits and
    re-formatting the stored float32 to that many digits gives back the
    source value exactly (float32 holds the published value faithfully),
  * the value lies in its Bunge / dot-product domain.

It then checks the sample index fields (min/max from the stored float32,
sha256, sizes), rejects constant or degenerate samples (fewer than 1,000
distinct values or one value covering more than half the pixels), reports
the masked (Error = -3) pixel share per section, and checks manifest totals.
Missing-value policy is the build's: nothing is dropped or substituted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "nist_ambench2022_in718_ebsd_euler_angles_f32"
GRID = 750
NPIX = GRID * GRID
# column name -> (series id, max fractional digits, lo, hi)
SPEC = {
    "Euler1": ("ebsd_euler1_f32", 3, 0.0, 360.0),
    "Euler2": ("ebsd_euler2_f32", 3, 0.0, 180.0),
    "Euler3": ("ebsd_euler3_f32", 3, 0.0, 360.0),
    "MAD": ("ebsd_di_dot_product_f32", 5, 0.0, 1.0),
}
FIXED = {"dataset_id": DATASET_ID, "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
         "endianness": "little", "element_size_bytes": 4}
MIN_DISTINCT = 1000
MAX_TOP_SHARE = 0.5


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def load_columns(path: Path) -> tuple[dict[str, list[str]], Counter]:
    text = path.read_bytes().decode("ascii")
    if not text.startswith("Channel Text File\r\n"):
        fail(f"{path.name}: not a Channel Text File")
    lines = text.split("\r\n")
    if lines[-1] != "":
        fail(f"{path.name}: file does not end with CRLF")
    lines.pop()
    start = next((i for i, l in enumerate(lines[:64]) if l.startswith("Phase\tX\tY\t")), None)
    if start is None:
        fail(f"{path.name}: no column line")
    names = lines[start].split("\t")
    hdr = {l.split("\t")[0]: l.split("\t")[1].strip() for l in lines[1:start] if "\t" in l}
    if hdr.get("XCells") != str(GRID) or hdr.get("YCells") != str(GRID):
        fail(f"{path.name}: header grid {hdr.get('XCells')}x{hdr.get('YCells')}")
    if float(hdr.get("XStep", "nan")) != 1.0 or float(hdr.get("YStep", "nan")) != 1.0:
        fail(f"{path.name}: header step {hdr.get('XStep')}/{hdr.get('YStep')}")
    rows = lines[start + 1:]
    if len(rows) != NPIX:
        fail(f"{path.name}: {len(rows)} data rows != {NPIX}")
    ix, iy, ie = names.index("X"), names.index("Y"), names.index("Error")
    want = {name: names.index(name) for name in SPEC}
    out: dict[str, list[str]] = {name: [None] * NPIX for name in SPEC}
    errors: Counter = Counter()
    width = len(names)
    for k, row in enumerate(rows):
        f = row.split("\t")
        if len(f) != width:
            fail(f"{path.name}: data row {k} has {len(f)} fields")
        if k == 0:
            gx, gy = 0, 0
        else:
            gy, gx = divmod(k - 1, GRID)
            gx += 1
        if float(f[ix]) != gx or float(f[iy]) != gy:
            fail(f"{path.name}: data row {k} at ({f[ix]}, {f[iy]}), expected ({gx}, {gy})")
        errors[f[ie]] += 1
        for name, i in want.items():
            out[name][k] = f[i]
    return out, errors


def check_values(tag: str, tokens: list[str], data: bytes, digits: int, lo: float, hi: float) -> tuple[float, float, int, float]:
    stored = struct.unpack(f"<{NPIX}f", data)
    fmt = f".{digits}f"
    pack = struct.Struct("<f").pack
    for k, (tok, val) in enumerate(zip(tokens, stored)):
        src = float(tok)
        dot = tok.find(".")
        if dot >= 0 and len(tok) - dot - 1 > digits:
            fail(f"{tag}: pixel {k} source {tok!r} has more than {digits} fractional digits")
        if pack(src) != data[4 * k:4 * k + 4]:
            fail(f"{tag}: pixel {k} stored {val!r} is not the float32 nearest to source {tok!r}")
        if float(format(val, fmt)) != src:
            fail(f"{tag}: pixel {k} stored float32 {val!r} does not round-trip to source {tok!r}")
        if not (lo <= val <= hi):
            fail(f"{tag}: pixel {k} value {val!r} outside [{lo}, {hi}]")
    counts = Counter(stored)
    top = counts.most_common(1)[0][1] / NPIX
    return min(stored), max(stored), len(counts), top


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--sections", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    root: Path = args.data_root
    downloads = root / "downloads" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"

    specs = []
    for line in args.sections.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            s, size, sha = line.split("\t")
            specs.append((int(s), int(size), sha))
    if len(specs) != 28 or len({s for s, _, _ in specs}) != 28:
        fail(f"expected 28 distinct pinned sections, got {len(specs)}")

    if not index_path.is_file():
        fail(f"missing index {index_path}")
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {}
    for r in rows:
        key = (r.get("series_id"), r.get("section"))
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r
    if len(rows) != len(SPEC) * len(specs):
        fail(f"index has {len(rows)} rows, expected {len(SPEC) * len(specs)}")

    totals = {sid: [0, 0] for sid, *_ in SPEC.values()}
    masked_all = []
    for section, size, sha in specs:
        name = f"LEROY_0118_EBSD_1_Section_{section}_DI_REFINED_masked.ctf"
        src = downloads / name
        if not src.is_file() or src.stat().st_size != size:
            fail(f"{src}: missing or wrong size")
        if sha256_file(src) != sha:
            fail(f"{name}: sha256 mismatch with pinned {sha}")
        tokens, errors = load_columns(src)
        masked = errors.get("-3", 0) / NPIX
        masked_all.append(masked)
        report = [f"section={section}", f"error_codes={dict(sorted(errors.items()))}", f"masked={masked:.4f}"]
        for field, (sid, digits, lo, hi) in SPEC.items():
            row = by_key.get((sid, section))
            if row is None:
                fail(f"no index row for {sid}/{section}")
            for k, v in FIXED.items():
                if row.get(k) != v:
                    fail(f"{sid}/{section}: index {k}={row.get(k)!r} != {v!r}")
            rel = f"samples/{DATASET_ID}/{sid}/section_{section:03d}.bin"
            if row.get("sample_path") != rel:
                fail(f"{sid}/{section}: sample_path {row.get('sample_path')!r} != {rel!r}")
            data = (root / rel).read_bytes()
            if len(data) != 4 * NPIX or row.get("sample_size_bytes") != len(data) or row.get("value_count") != NPIX:
                fail(f"{sid}/{section}: size fields {row.get('sample_size_bytes')}/{row.get('value_count')} vs {len(data)}")
            if row.get("sha256") != hashlib.sha256(data).hexdigest():
                fail(f"{sid}/{section}: sha256 mismatch")
            vmin, vmax, distinct, top = check_values(f"{sid}/{section}", tokens[field], data, digits, lo, hi)
            if distinct < MIN_DISTINCT or vmax <= vmin:
                fail(f"{sid}/{section}: only {distinct} distinct values (degenerate)")
            if top > MAX_TOP_SHARE:
                fail(f"{sid}/{section}: one value covers {top:.3f} of the pixels")
            if row.get("min") != vmin or row.get("max") != vmax or row.get("distinct_values") != distinct:
                fail(f"{sid}/{section}: index min/max/distinct {row.get('min')}/{row.get('max')}/"
                     f"{row.get('distinct_values')} != stored {vmin}/{vmax}/{distinct}")
            if abs(row.get("masked_error_minus3_fraction", -1) - masked) > 1e-6:
                fail(f"{sid}/{section}: index masked fraction disagrees")
            report.append(f"{field}={vmin:.5g}..{vmax:.5g} distinct={distinct} top_share={top:.5f}")
            totals[sid][0] += 1
            totals[sid][1] += len(data)
        print(" ".join(report), flush=True)

    agg = hashlib.sha256()
    for r in sorted(rows, key=lambda r: (r["series_id"], r["section"])):
        agg.update((root / r["sample_path"]).read_bytes())
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    for sid, *_ in SPEC.values():
        s = mseries.get(sid)
        if s is None:
            fail(f"manifest lacks series {sid}")
        if s.get("sample_count") != totals[sid][0] or s.get("total_size_bytes") != totals[sid][1]:
            fail(f"manifest {sid}: {s.get('sample_count')}/{s.get('total_size_bytes')} != realized {totals[sid]}")
        print(f"series={sid} samples={totals[sid][0]} bytes={totals[sid][1]}")
    print(f"masked_fraction_min={min(masked_all):.4f} masked_fraction_max={max(masked_all):.4f} "
          f"masked_fraction_mean={sum(masked_all) / len(masked_all):.4f}")
    print(f"aggregate_sha256={agg.hexdigest()}")
    print("verify_status=ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
