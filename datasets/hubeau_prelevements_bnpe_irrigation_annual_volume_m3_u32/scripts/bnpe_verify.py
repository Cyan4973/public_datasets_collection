#!/usr/bin/env python3
"""Independent verification: re-derive every sample from the raw page files
(discovered by glob, not from the build's bookkeeping), compare byte for byte,
and check the index, the manifest totals and degeneracy rules."""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hubeau_prelevements_bnpe_irrigation_annual_volume_m3_u32"
PRIMARY = "bnpe_irrigation_annual_volume_m3_u32"
AUX = "bnpe_irrigation_ouvrage_code_number_u32"
YEARS = range(2008, 2025)
PAGE_RE = re.compile(r"^chroniques_IRR_(\d{4})_p(\d{3})\.json$")
MAX_FILL = 0.80


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {message}")


def rederive(page_dir: Path) -> dict[int, tuple[list[int], list[int], int]]:
    by_year: dict[int, list[tuple[int, Path]]] = collections.defaultdict(list)
    for path in page_dir.iterdir():
        match = PAGE_RE.match(path.name)
        if match:
            by_year[int(match.group(1))].append((int(match.group(2)), path))
    if sorted(by_year) != list(YEARS):
        fail(f"page years {sorted(by_year)} != {list(YEARS)}")
    out = {}
    for year in YEARS:
        pages = sorted(by_year[year])
        if [p for p, _ in pages] != list(range(1, len(pages) + 1)):
            fail(f"year {year}: non-contiguous pages {[p for p, _ in pages]}")
        rows, counts = [], set()
        for _, path in pages:
            doc = json.loads(path.read_text(encoding="utf-8"))
            counts.add(doc["count"])
            rows += doc["data"]
        if len(counts) != 1 or len(rows) != counts.pop():
            fail(f"year {year}: rows do not add up to the API count")
        triples = []
        for row in rows:
            if row["annee"] != year or row["code_usage"] != "IRR":
                fail(f"year {year}: foreign row {row}")
            # Retention policy, restated: realised abstraction, non-null volume,
            # measured (MED/MES), not flagged incorrect.
            ok = (
                row["code_statut_instruction"] == "REA"
                and row["volume"] is not None
                and row["code_mode_obtention_volume"] in ("MED", "MES")
                and str(row["code_statut_volume"]) != "3"
                and str(row["code_qualification_volume"]) != "2"
                and row["volume"] >= 0  # negative volumes: dropped (one row, 2008)
            )
            if not ok:
                continue
            volume = row["volume"]
            if volume != int(volume) or not (0 <= volume < 2**32):
                fail(f"year {year}: kept volume {volume!r} is not an exact uint32 integer")
            triples.append((row["code_ouvrage"], row["code_mode_obtention_volume"], int(volume)))
        # Identical (code, mode, volume) duplicates (validation-status variants
        # of one record) collapse to a single copy; at most 10 per year.
        n_raw = len(triples)
        triples = sorted(set(triples))
        if n_raw - len(triples) > 10:
            fail(f"year {year}: {n_raw - len(triples)} identical duplicate rows")
        out[year] = ([t[2] for t in triples], [int(t[0][3:]) for t in triples], len(rows))
    return out


def read_u32(path: Path) -> list[int]:
    data = path.read_bytes()
    if len(data) % 4:
        fail(f"{path}: size not a multiple of 4")
    arr = array.array("I")
    if arr.itemsize != 4:
        fail("platform array('I') is not 4 bytes")
    arr.frombytes(data)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tolist()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    args = parser.parse_args()
    root: Path = args.data_root
    expected = rederive(root / "downloads" / DATASET_ID / "chroniques")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key = {(r["series_id"], r["year"]): r for r in rows}
    if len(by_key) != len(rows) or len(rows) != 2 * len(YEARS):
        fail(f"index has {len(rows)} rows, expected {2 * len(YEARS)} unique (series, year)")

    totals = collections.Counter()
    all_values: list[int] = []
    for year in YEARS:
        values, codes, source_rows = expected[year]
        if len(values) < 1000:
            fail(f"year {year}: only {len(values)} retained values")
        for sid, want in ((PRIMARY, values), (AUX, codes)):
            row = by_key.get((sid, year))
            if row is None:
                fail(f"index lacks {sid} {year}")
            for key, val in (("dataset_id", DATASET_ID), ("numeric_kind", "uint"), ("bit_width", 32),
                             ("endianness", "little"), ("element_size_bytes", 4),
                             ("role", "primary" if sid == PRIMARY else "auxiliary")):
                if row.get(key) != val:
                    fail(f"{sid} {year}: index {key}={row.get(key)!r} != {val!r}")
            path = root / row["sample_path"]
            if row["sample_path"] != f"samples/{DATASET_ID}/{sid}/annee_{year}.u32":
                fail(f"{sid} {year}: unexpected sample_path {row['sample_path']}")
            got = read_u32(path)
            if got != want:
                fail(f"{sid} {year}: sample content differs from re-derivation")
            size = path.stat().st_size
            if row["value_count"] != len(want) or row["sample_size_bytes"] != size or size != 4 * len(want):
                fail(f"{sid} {year}: index size fields disagree with file")
            if row["min"] != min(want) or row["max"] != max(want) or row["source_rows"] != source_rows:
                fail(f"{sid} {year}: index min/max/source_rows disagree")
            if row["sha256"] != hashlib.sha256(path.read_bytes()).hexdigest():
                fail(f"{sid} {year}: sha256 mismatch")
            totals[(sid, "samples")] += 1
            totals[(sid, "bytes")] += size
        if any(b < a for a, b in zip(codes, codes[1:])):
            fail(f"year {year}: auxiliary codes are not in ascending order")
        top = collections.Counter(values).most_common(1)[0][1] / len(values)
        if top >= MAX_FILL:
            fail(f"year {year}: one value fills {top:.3f} of the sample")
        if len(set(values)) < 1000:
            fail(f"year {year}: only {len(set(values))} distinct values (degenerate)")
        if sum(1 for v in values if v > 65535) < 0.05 * len(values):
            fail(f"year {year}: fewer than 5% of values use the upper 16 bits")
        all_values += values
        print(f"ok year={year} values={len(values)} zeros={values.count(0)} top_fill={top:.4f} max={max(values)}")

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    for series in manifest["series"]:
        sid = series["id"]
        if series["sample_count"] != totals[(sid, "samples")] or series["total_size_bytes"] != totals[(sid, "bytes")]:
            fail(f"manifest {sid}: sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                 f"!= realized {totals[(sid, 'samples')]}/{totals[(sid, 'bytes')]}")
    if len(set(all_values)) < 10000:
        fail("fewer than 10,000 distinct volumes overall")
    print(f"verify ok samples={totals[(PRIMARY, 'samples')]} primary_values={len(all_values)} "
          f"primary_bytes={totals[(PRIMARY, 'bytes')]} aux_bytes={totals[(AUX, 'bytes')]}")


if __name__ == "__main__":
    main()
