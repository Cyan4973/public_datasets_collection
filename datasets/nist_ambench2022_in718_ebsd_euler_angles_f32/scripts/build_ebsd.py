#!/usr/bin/env python3
"""Build float32 EBSD orientation-map samples from the 28 pinned AM Bench 2022
IN718 serial sections (EMsoft dictionary-indexed + refined .ctf, local files only).

Each .ctf is streamed line by line. After the header and the column line
(Phase X Y Bands Error Euler1 Euler2 Euler3 MAD BC BS), the file must hold
exactly 750 x 750 = 562,500 data rows in row-major scan order. Row k is
physically at (k % 750, k // 750), but EMsoft 5.0 writes its X/Y labels with an
off-by-one: row 0 is labelled (0, 0) and row k >= 1 is labelled
(X, Y) = ((k - 1) % 750 + 1, (k - 1) // 750), so X labels run 1..750 and lag
one row at each line start. Every row must carry exactly that label (written
"<int>.0"); any other label sequence is fatal. For each section the
decimal Euler1, Euler2, Euler3 (Bunge, degrees) and MAD (here the EMsoft
dictionary dot product, header "MAD=CI") strings are parsed and stored as
IEEE-754 float32 little-endian, one 750 x 750 raster per section per field.
No pixel is dropped or altered; masked pixels (Error = -3) are kept. Any
malformed row, non-finite value, out-of-domain value, wrong row count or
off-order row is fatal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from array import array
from pathlib import Path

DATASET_ID = "nist_ambench2022_in718_ebsd_euler_angles_f32"
GRID = 750
NPIX = GRID * GRID
COLUMNS = [b"Phase", b"X", b"Y", b"Bands", b"Error", b"Euler1", b"Euler2", b"Euler3", b"MAD", b"BC", b"BS"]
# field -> (series id, column index, lower bound, upper bound)
FIELDS = {
    "Euler1": ("ebsd_euler1_f32", 5, 0.0, 360.0),
    "Euler2": ("ebsd_euler2_f32", 6, 0.0, 180.0),
    "Euler3": ("ebsd_euler3_f32", 7, 0.0, 360.0),
    "MAD": ("ebsd_di_dot_product_f32", 8, 0.0, 1.0),
}


def fail(msg: str) -> None:
    raise SystemExit(f"BUILD FAIL: {msg}")


def read_sections(path: Path) -> list[tuple[int, int, str]]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            s, size, sha = line.split("\t")
            out.append((int(s), int(size), sha))
    return out


def parse_section(path: Path) -> tuple[dict[str, array], dict]:
    xs = [b"%d.0" % i for i in range(GRID + 1)]
    cols = {f: array("f") for f in FIELDS}
    err_counts: dict[str, int] = {}
    phase_counts: dict[str, int] = {}
    with path.open("rb") as fh:
        header_lines = 0
        for raw in fh:
            header_lines += 1
            if raw.rstrip(b"\r\n").split(b"\t") == COLUMNS:
                break
            if header_lines > 64:
                fail(f"{path.name}: column line not found in the first 64 lines")
        else:
            fail(f"{path.name}: no column line")
        k = 0
        appenders = [(cols[f].append, spec[1], spec[2], spec[3], f) for f, spec in FIELDS.items()]
        for raw in fh:
            cells = raw.rstrip(b"\r\n").split(b"\t")
            if len(cells) != 11:
                fail(f"{path.name}: data row {k} has {len(cells)} fields")
            if k >= NPIX:
                fail(f"{path.name}: more than {NPIX} data rows")
            lx, ly = (0, 0) if k == 0 else ((k - 1) % GRID + 1, (k - 1) // GRID)
            if cells[1] != xs[lx] or cells[2] != xs[ly]:
                fail(f"{path.name}: data row {k} labelled X={cells[1]!r} Y={cells[2]!r}, expected the EMsoft "
                     f"row-major label ({lx}, {ly})")
            for app, idx, lo, hi, f in appenders:
                v = float(cells[idx])
                if not (lo <= v <= hi):  # also rejects NaN
                    fail(f"{path.name}: data row {k} {f}={cells[idx]!r} outside [{lo}, {hi}]")
                app(v)
            e = cells[4].decode("ascii")
            err_counts[e] = err_counts.get(e, 0) + 1
            p = cells[0].decode("ascii")
            phase_counts[p] = phase_counts.get(p, 0) + 1
            k += 1
    if k != NPIX:
        fail(f"{path.name}: {k} data rows != {NPIX}")
    return cols, {"error_counts": err_counts, "phase_counts": phase_counts, "header_lines": header_lines}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--sections", type=Path, required=True)
    args = ap.parse_args()
    root: Path = args.data_root
    downloads = root / "downloads" / DATASET_ID
    samples = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    sections = read_sections(args.sections)
    if len(sections) != 28:
        fail(f"sections.tsv lists {len(sections)} sections, expected 28")
    for d in (samples, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for sid, *_ in FIELDS.values():
        sdir = samples / sid
        sdir.mkdir(parents=True, exist_ok=True)
        for old in sdir.glob("*.bin"):
            old.unlink()

    index_rows: list[dict] = []
    stats: list[dict] = []
    for section, size, _sha in sections:
        src = downloads / f"LEROY_0118_EBSD_1_Section_{section}_DI_REFINED_masked.ctf"
        if not src.is_file():
            fail(f"missing local file {src}")
        if src.stat().st_size != size:
            fail(f"{src.name}: size {src.stat().st_size} != pinned {size}")
        cols, info = parse_section(src)
        masked = info["error_counts"].get("-3", 0) / NPIX
        entry = {"section": section, "source_file": src.name, "rows": NPIX,
                 "error_counts": info["error_counts"], "phase_counts": info["phase_counts"],
                 "masked_error_minus3_fraction": round(masked, 6)}
        for field, (sid, _idx, _lo, _hi) in FIELDS.items():
            arr = cols[field]
            if sys.byteorder != "little":
                arr.byteswap()
            data = arr.tobytes()
            if sys.byteorder != "little":
                arr.byteswap()
            vmin, vmax = min(arr), max(arr)  # values of the stored float32
            if not (math.isfinite(vmin) and math.isfinite(vmax)):
                fail(f"section {section} {field}: non-finite values")
            distinct = len(set(data[i:i + 4] for i in range(0, len(data), 4)))
            rel = Path("samples") / DATASET_ID / sid / f"section_{section:03d}.bin"
            tmp = root / (str(rel) + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, root / rel)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(rel),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(data),
                "value_count": len(arr),
                "section": section,
                "source_file": src.name,
                "source_field": field,
                "shape": [GRID, GRID],
                "axes": ["scan_y", "scan_x"],
                "step_um": 1.0,
                "min": vmin,
                "max": vmax,
                "distinct_values": distinct,
                "masked_error_minus3_fraction": round(masked, 6),
                "sha256": hashlib.sha256(data).hexdigest(),
            })
            entry[f"{field}_min"], entry[f"{field}_max"], entry[f"{field}_distinct"] = vmin, vmax, distinct
        stats.append(entry)
        print(f"section={section} rows={NPIX} errors={info['error_counts']} phases={info['phase_counts']} "
              f"masked={masked:.4f} " + " ".join(
                  f"{f}={entry[f + '_min']:.5g}..{entry[f + '_max']:.5g}/d{entry[f + '_distinct']}" for f in FIELDS),
              flush=True)

    index_rows.sort(key=lambda r: (r["series_id"], r["section"]))
    tmp = index_dir / "samples.jsonl.tmp"
    with tmp.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")
    (filtered / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    for sid, *_ in FIELDS.values():
        rows = [r for r in index_rows if r["series_id"] == sid]
        print(f"series={sid} samples={len(rows)} bytes={sum(r['sample_size_bytes'] for r in rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
