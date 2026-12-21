#!/usr/bin/env python3
"""Independent verification of the Juno FGM perijove 1-s planetocentric BX f64 samples.

Does not import fgm.py or build.py. Re-reads every label with its own
line-oriented PDS3 parser, re-slices BX by the label's START_BYTE/BYTES
(instead of whitespace tokens), re-derives time order from the integer UTC
columns (instead of decimal day), and checks that every stored float64
formats back to the exact F12.2 source text.
"""
from __future__ import annotations

import collections
import hashlib
import json
import math
import statistics
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "pds_ppi_juno_fgm_perijove_1s_planetocentric_bx_f64"
SERIES_ID = "bx_planetocentric_1s_f64"


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL {msg}")


def read_label(path: Path) -> dict:
    """Minimal PDS3 reader: top-level keywords plus COLUMN objects (by NAME)."""
    top: dict[str, str] = {}
    columns: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    in_string = False
    for raw in path.read_text(encoding="ascii").splitlines():
        line = raw.rstrip()
        if in_string:
            if line.count('"') % 2 == 1:
                in_string = False
            continue
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if val.count('"') % 2 == 1:
            in_string = True
        if key == "OBJECT" and val == "COLUMN":
            current = {}
            continue
        if key == "END_OBJECT" and val == "COLUMN":
            if current is not None:
                columns[current.get("NAME", "").strip('"')] = current
            current = None
            continue
        target = current if current is not None else top
        target.setdefault(key, val)
    return {"top": top, "columns": columns}


def main() -> int:
    recipe_dir = Path(sys.argv[1])
    data_root = Path(sys.argv[2])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    mseries = series[0]
    prod_dir = data_root / "downloads" / DATASET_ID / "products"
    sample_dir = data_root / mseries["output_path"]
    index_path = data_root / manifest["processing"]["sample_index_path"]

    lines = (recipe_dir / "sources.tsv").read_text(encoding="ascii").splitlines()
    hdr = lines[0].split("\t")
    sources = [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l]
    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(index) != len(sources):
        fail(f"index has {len(index)} rows, sources.tsv {len(sources)}")
    by_path = {r["sample_path"]: r for r in index}
    expected_files = set()
    total_values = total_bytes = 0
    counts = []
    hashes = set()
    pjs = set()
    all_f32 = 0

    for src in sources:
        name = src["stem"].rsplit("/", 1)[-1]
        lbl_path = prod_dir / f"{name}.lbl"
        sts_path = prod_dir / f"{name}.sts"
        if hashlib.md5(lbl_path.read_bytes()).hexdigest() != src["label_md5"]:
            fail(f"label MD5 {name}")
        sts = sts_path.read_bytes()
        if hashlib.md5(sts).hexdigest() != src["sts_md5"]:
            fail(f"sts MD5 {name}")
        lab = read_label(lbl_path)
        top, cols = lab["top"], lab["columns"]
        if top.get("STANDARD_DATA_PRODUCT_ID") != '"PC 1 SECOND"' or top.get("MD5_CHECKSUM") != f'"{src["sts_md5"]}"':
            fail(f"label product type / checksum {name}")
        if int(top["ORBIT_NUMBER"]) != int(src["perijove"]):
            fail(f"ORBIT_NUMBER {name}")
        bx = cols.get("BX PLANETOCENTRIC")
        if not bx or bx.get("UNIT") != '"NT"' or bx.get("FORMAT") != '"F12.2"':
            fail(f"BX PLANETOCENTRIC column {name}")
        start, width = int(bx["START_BYTE"]), int(bx["BYTES"])
        rows, row_bytes = int(top["ROWS"]), int(top["ROW_BYTES"])
        ptr = top["^TABLE"]
        offset = int(ptr.split(",")[1].strip().split("<")[0])
        if offset - 1 + rows * row_bytes != len(sts):
            fail(f"table geometry {name}")

        rel = f"{mseries['output_path'].rstrip('/')}/{name}.f64"
        expected_files.add(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"index row missing for {rel}")
        payload = (data_root / rel).read_bytes()
        if len(payload) != rows * 8:
            fail(f"{rel} holds {len(payload)} bytes, expected ROWS x 8 = {rows * 8}")
        stored = struct.unpack(f"<{rows}d", payload)

        prev_t = None
        gaps = 0
        max_step = 0.0
        for i in range(rows):
            line = sts[offset - 1 + i * row_bytes: offset - 1 + (i + 1) * row_bytes].decode("ascii")
            field = line[start - 1: start - 1 + width].strip()
            v = stored[i]
            if not math.isfinite(v) or f"{v:.2f}" != field or v != float(field):
                fail(f"{name} row {i}: stored {v!r} does not format back to source text {field!r}")
            yr, doy, hh, mm, ss, ms = (int(x) for x in line[2:23].split())
            t = ((doy * 24 + hh) * 60 + mm) * 60 + ss + ms / 1000.0
            if prev_t is not None:
                step = t - prev_t
                if step <= 0:
                    fail(f"{name} row {i}: non-increasing UTC")
                if step > 1.5:
                    gaps += 1
                max_step = max(max_step, step)
            prev_t = t

        n = len(stored)
        mode_count = collections.Counter(stored).most_common(1)[0][1]
        distinct = len(set(stored))
        if distinct < 1000 or mode_count > 0.5 * n or min(stored) == max(stored):
            fail(f"{name} degenerate (distinct={distinct}, mode={mode_count}/{n})")
        sha = hashlib.sha256(payload).hexdigest()
        if sha in hashes:
            fail(f"{name} duplicate payload")
        hashes.add(sha)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(payload), "value_count": n, "min": min(stored), "max": max(stored),
            "distinct_values": distinct, "sha256": sha, "gaps_over_1p5s": gaps, "perijove": int(src["perijove"]),
        }
        for key, val in checks.items():
            if row.get(key) != val:
                fail(f"{rel} index {key}={row.get(key)!r}, recomputed {val!r}")
        if abs(row["max_step_s"] - max_step) > 0.01:
            fail(f"{rel} index max_step_s {row['max_step_s']} vs recomputed {max_step}")
        pjs.add(int(src["perijove"]))
        all_f32 += sum(1 for x in stored if struct.unpack("<f", struct.pack("<f", x))[0] == x)
        total_values += n
        total_bytes += len(payload)
        counts.append(n)

    on_disk = {str(p.relative_to(data_root)) for p in sample_dir.iterdir()}
    if on_disk != expected_files:
        fail(f"sample directory holds unexpected files: {sorted(on_disk ^ expected_files)[:5]}")
    if len(pjs) != len(sources):
        fail("duplicate perijove")
    if len(sources) != mseries["sample_count"] or total_bytes != mseries["total_size_bytes"]:
        fail(f"manifest sample_count/total_size_bytes {mseries['sample_count']}/{mseries['total_size_bytes']} "
             f"!= realized {len(sources)}/{total_bytes}")
    median = statistics.median(counts)
    if not (total_values >= 10000 or total_bytes >= 100_000) or median < 1000:
        fail("acceptance floor not met")
    print(f"verify ok samples={len(sources)} values={total_values} bytes={total_bytes} median_values={median} "
          f"min_values={min(counts)} float32_exact_share={all_f32 / total_values:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
