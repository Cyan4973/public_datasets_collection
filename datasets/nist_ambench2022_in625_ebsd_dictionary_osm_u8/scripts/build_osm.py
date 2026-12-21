#!/usr/bin/env python3
"""Build uint8 EMsoft orientation-similarity-map (OSM) samples from the 51
pinned AM Bench 2022 IN625 serial sections (EMsoft dictionary-indexed + refined
.ctf, local files only).

Each .ctf is streamed line by line. After the header and the column line
(Phase X Y Bands Error Euler1 Euler2 Euler3 MAD BC BS), the file must hold
exactly 750 x 750 = 562,500 data rows in row-major scan order. Row k is
physically at (k % 750, k // 750), but EMsoft 5.0 writes its X/Y labels with an
off-by-one: row 0 is labelled (0, 0) and row k >= 1 is labelled
(X, Y) = ((k - 1) % 750 + 1, (k - 1) // 750). Every row must carry exactly that
label (written "<int>.0"); any other label sequence is fatal.

The BC column (header banner 'BC=OSM') must be a plain decimal integer in
0..255; it is written unchanged as one uint8 byte per pixel, one 750 x 750
raster per section, in file row order. No pixel is dropped or altered;
masked pixels (Error = -3) keep their published OSM value. Any malformed row,
non-integer or out-of-range BC, wrong row count or off-order row is fatal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

DATASET_ID = "nist_ambench2022_in625_ebsd_dictionary_osm_u8"
SERIES_ID = "ebsd_osm_u8"
EXPECTED_SECTIONS = 51
GRID = 750
NPIX = GRID * GRID
COLUMNS = [b"Phase", b"X", b"Y", b"Bands", b"Error", b"Euler1", b"Euler2", b"Euler3", b"MAD", b"BC", b"BS"]
BC_COL = 9
MAX_TOP_SHARE = 0.8
MIN_DISTINCT = 16


def fail(msg: str) -> None:
    raise SystemExit(f"BUILD FAIL: {msg}")


def read_sections(path: Path) -> list[tuple[int, int, str]]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            s, size, sha = line.split("\t")
            out.append((int(s), int(size), sha))
    return out


def parse_section(path: Path) -> tuple[bytearray, dict]:
    labels = [b"%d.0" % i for i in range(GRID + 1)]
    bc_values = {b"%d" % v: v for v in range(256)}
    out = bytearray(NPIX)
    err_counts: dict[str, int] = {}
    phase_counts: dict[str, int] = {}
    masked_hist = [0] * 256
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
        for raw in fh:
            cells = raw.rstrip(b"\r\n").split(b"\t")
            if len(cells) != 11:
                fail(f"{path.name}: data row {k} has {len(cells)} fields")
            if k >= NPIX:
                fail(f"{path.name}: more than {NPIX} data rows")
            lx, ly = (0, 0) if k == 0 else ((k - 1) % GRID + 1, (k - 1) // GRID)
            if cells[1] != labels[lx] or cells[2] != labels[ly]:
                fail(f"{path.name}: data row {k} labelled X={cells[1]!r} Y={cells[2]!r}, expected the EMsoft "
                     f"row-major label ({lx}, {ly})")
            v = bc_values.get(cells[BC_COL])
            if v is None:
                fail(f"{path.name}: data row {k} BC={cells[BC_COL]!r} is not a canonical integer in 0..255")
            out[k] = v
            e = cells[4].decode("ascii")
            err_counts[e] = err_counts.get(e, 0) + 1
            if e == "-3":
                masked_hist[v] += 1
            p = cells[0].decode("ascii")
            phase_counts[p] = phase_counts.get(p, 0) + 1
            k += 1
    if k != NPIX:
        fail(f"{path.name}: {k} data rows != {NPIX}")
    return out, {"error_counts": err_counts, "phase_counts": phase_counts, "masked_hist": masked_hist}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--sections", type=Path, required=True)
    args = ap.parse_args()
    root: Path = args.data_root
    downloads = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    sections = read_sections(args.sections)
    if len(sections) != EXPECTED_SECTIONS:
        fail(f"sections.tsv lists {len(sections)} sections, expected {EXPECTED_SECTIONS}")
    for d in (sdir, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()

    index_rows: list[dict] = []
    stats: list[dict] = []
    for section, size, _sha in sections:
        src = downloads / f"LEROY_0113_EBSD_1_Section_{section}_DI_REFINED_masked.ctf"
        if not src.is_file():
            fail(f"missing local file {src}")
        if src.stat().st_size != size:
            fail(f"{src.name}: size {src.stat().st_size} != pinned {size}")
        data, info = parse_section(src)
        hist = [0] * 256
        for v in data:
            hist[v] += 1
        distinct = sum(1 for c in hist if c)
        top_value = max(range(256), key=lambda v: hist[v])
        top_share = hist[top_value] / NPIX
        vmin = min(v for v in range(256) if hist[v])
        vmax = max(v for v in range(256) if hist[v])
        if distinct < MIN_DISTINCT or vmax <= vmin:
            fail(f"section {section}: only {distinct} distinct OSM values (degenerate)")
        if top_share >= MAX_TOP_SHARE:
            fail(f"section {section}: OSM value {top_value} fills {top_share:.3f} of the pixels")
        n_masked = info["error_counts"].get("-3", 0)
        masked = n_masked / NPIX
        mean_all = sum(v * c for v, c in enumerate(hist)) / NPIX
        mh = info["masked_hist"]
        mean_masked = (sum(v * c for v, c in enumerate(mh)) / n_masked) if n_masked else None
        mean_unmasked = ((mean_all * NPIX - (mean_masked or 0) * n_masked) / (NPIX - n_masked)) if n_masked < NPIX else None
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"section_{section:03d}.bin"
        tmp = root / (str(rel) + ".tmp")
        tmp.write_bytes(bytes(data))
        os.replace(tmp, root / rel)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(rel),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "section": section,
            "source_file": src.name,
            "source_field": "BC (EMsoft OSM)",
            "shape": [GRID, GRID],
            "axes": ["scan_y", "scan_x"],
            "step_um": 1.0,
            "min": vmin,
            "max": vmax,
            "distinct_values": distinct,
            "top_value": top_value,
            "top_share": round(top_share, 6),
            "masked_error_minus3_fraction": round(masked, 6),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        entry = {"section": section, "source_file": src.name, "rows": NPIX,
                 "error_counts": info["error_counts"], "phase_counts": info["phase_counts"],
                 "masked_error_minus3_fraction": round(masked, 6), "min": vmin, "max": vmax,
                 "distinct": distinct, "top_value": top_value, "top_share": round(top_share, 6),
                 "mean": round(mean_all, 3),
                 "mean_masked": None if mean_masked is None else round(mean_masked, 3),
                 "mean_unmasked": None if mean_unmasked is None else round(mean_unmasked, 3)}
        stats.append(entry)
        print(f"section={section} rows={NPIX} errors={info['error_counts']} phases={info['phase_counts']} "
              f"masked={masked:.4f} osm={vmin}..{vmax} distinct={distinct} top={top_value}@{top_share:.4f} "
              f"mean={mean_all:.1f} mean_masked={entry['mean_masked']} mean_unmasked={entry['mean_unmasked']}",
              flush=True)

    index_rows.sort(key=lambda r: r["section"])
    tmp = index_dir / "samples.jsonl.tmp"
    with tmp.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")
    (filtered / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(f"series={SERIES_ID} samples={len(index_rows)} bytes={sum(r['sample_size_bytes'] for r in index_rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
