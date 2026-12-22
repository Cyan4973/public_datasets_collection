#!/usr/bin/env python3
"""Independent verifier for etalab_geodvf_residential_built_surface_m2_u16.

usage: verify_geodvf.py REPO_ROOT DATA_ROOT RECIPE_DIR

Re-derives every sample from the local annual files with its own parser
(csv.reader + column positions, not the build's DictReader path), applying the
same policy: rows with type_local Appartement/Maison only; empty surface ->
missing (dropped, <= 1% of a year's residential rows); non-digit surface,
zero, > 65535, malformed row, foreign code_departement or a date outside the
year -> fatal.  Then checks
sample bytes, index fields (sha256, min/max from the stored uint16, counts),
manifest totals, and rejects constant, low-diversity, zero-containing or
duplicate samples.
"""
from __future__ import annotations

import array
import csv
import gzip
import hashlib
import io
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "etalab_geodvf_residential_built_surface_m2_u16"
SERIES_ID = "residential_built_surface_m2_u16"
csv.field_size_limit(1 << 24)
failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print("FAIL: " + msg, file=sys.stderr)


def main() -> int:
    repo_root, data_root, recipe_dir = (Path(a) for a in sys.argv[1:4])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        print("FATAL: manifest must declare exactly one %s series" % SERIES_ID, file=sys.stderr)
        return 1
    series = series[0]

    sources = []
    with open(recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                sources.append(dict(zip(cols, line.rstrip("\n").split("\t"))))

    expected: dict[str, tuple[bytes, dict]] = {}
    per_year: dict[str, list[int]] = {}
    for src in sources:
        year, dep = src["year"], src["departement"]
        path = data_root / "downloads" / DATASET_ID / year / (dep + ".csv.gz")
        raw = path.read_bytes()
        if len(raw) != int(src["size_bytes"]) or hashlib.md5(raw).hexdigest() != src["md5"]:
            fail("%s: size/md5 mismatch with sources.tsv" % path)
            continue
        arr = array.array("H")
        m = {"rows": 0, "res": 0, "empty": 0, "maison": 0, "appartement": 0}
        text = gzip.decompress(raw).decode("utf-8")
        rdr = csv.reader(io.StringIO(text, newline=""))
        head = next(rdr)
        if len(head) != 40:
            fail("%s: header has %d columns" % (path, len(head)))
            continue
        i_dep = head.index("code_departement")
        i_date = head.index("date_mutation")
        i_type = head.index("type_local")
        i_code = head.index("code_type_local")
        i_surf = head.index("surface_reelle_bati")
        for n, row in enumerate(rdr, start=1):
            if len(row) != 40:
                fail("%s row %d: %d fields" % (path, n, len(row)))
                return 1
            m["rows"] += 1
            if row[i_dep] != dep:
                fail("%s row %d: code_departement %s" % (path, n, row[i_dep]))
                return 1
            if row[i_date][:5] != year + "-":
                fail("%s row %d: date %s outside %s" % (path, n, row[i_date], year))
                return 1
            t = row[i_type]
            if t != "Maison" and t != "Appartement":
                continue
            if row[i_code] != ("1" if t == "Maison" else "2"):
                fail("%s row %d: code_type_local mismatch" % (path, n))
                return 1
            m["res"] += 1
            m["maison" if t == "Maison" else "appartement"] += 1
            s = row[i_surf]
            if not s:
                m["empty"] += 1
                continue
            if not (s.isascii() and s.isdigit()):
                fail("%s row %d: non-integer surface %r" % (path, n, s))
                return 1
            v = int(s)
            if v < 1 or v > 0xFFFF:
                fail("%s row %d: surface %d outside 1..65535" % (path, n, v))
                return 1
            arr.append(v)
        if sys.byteorder != "little":
            arr.byteswap()
        y = per_year.setdefault(year, [0, 0, 0])
        y[0] += 1
        y[1] += m["res"]
        y[2] += m["empty"]
        expected["samples/%s/%s/%s_%s.bin" % (DATASET_ID, SERIES_ID, year, dep)] = (arr.tobytes(), m)
    for year, (files, res, empty) in sorted(per_year.items()):
        print("%s: %d files, %d residential rows, %d empty surfaces" % (year, files, res, empty), flush=True)
        if files < 90:
            fail("%s: only %d département files" % (year, files))
        if empty > 0.01 * res:
            fail("%s: empty surfaces %d / %d exceed 1%%" % (year, empty, res))

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    paths = [r["sample_path"] for r in rows]
    if len(set(paths)) != len(paths):
        fail("duplicate sample_path in index")
    if set(paths) != set(expected):
        fail("index sample set differs from re-derived set (%d vs %d)" % (len(paths), len(expected)))
    on_disk = {"samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, p.name)
               for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    if on_disk != set(expected):
        fail("sample directory holds %d files, expected %d" % (len(on_disk), len(expected)))

    hashes: dict[str, str] = {}
    total_bytes = 0
    counts = []
    for r in rows:
        p = r["sample_path"]
        if p not in expected:
            continue
        want, m = expected[p]
        got = (data_root / p).read_bytes()
        if got != want:
            fail("%s: bytes differ from re-derivation" % p)
            continue
        vals = array.array("H")
        vals.frombytes(got)
        if sys.byteorder != "little":
            vals.byteswap()
        n = len(vals)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(got), "value_count": n,
            "min": min(vals) if n else None, "max": max(vals) if n else None,
            "distinct_values": len(set(vals)), "sha256": hashlib.sha256(got).hexdigest(),
            "source_rows": m["rows"], "residential_rows": m["res"], "maison_rows": m["maison"],
            "appartement_rows": m["appartement"], "empty_surface_dropped": m["empty"],
            "values_above_255": sum(1 for v in vals if v > 255),
            "consecutive_repeats": sum(1 for i in range(1, n) if vals[i] == vals[i - 1]),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail("%s: index %s=%r, expected %r" % (p, k, r.get(k), v))
        if n < 500:
            fail("%s: only %d values" % (p, n))
        if n and min(vals) == max(vals):
            fail("%s: constant sample" % p)
        if len(set(vals)) < 20:
            fail("%s: fewer than 20 distinct values" % p)
        if n and min(vals) == 0:
            fail("%s: contains zero" % p)
        if checks["sha256"] in hashes:
            fail("%s duplicates %s" % (p, hashes[checks["sha256"]]))
        hashes[checks["sha256"]] = p
        total_bytes += len(got)
        counts.append(n)

    if series.get("sample_count") != len(rows):
        fail("manifest sample_count %r != %d" % (series.get("sample_count"), len(rows)))
    if series.get("total_size_bytes") != total_bytes:
        fail("manifest total_size_bytes %r != %d" % (series.get("total_size_bytes"), total_bytes))
    if series.get("numeric_kind") != "uint" or series.get("bit_width") != 16 or series.get("endianness") != "little":
        fail("manifest numeric type mismatch")
    counts.sort()
    if counts:
        print("verified samples=%d values=%d bytes=%d median=%d min=%d" % (
            len(counts), sum(counts), total_bytes, counts[len(counts) // 2], counts[0]))
        if sum(counts) < 10000 or counts[len(counts) // 2] < 1000:
            fail("below acceptance floor")
    if failures:
        print("FATAL: %d verification failures" % len(failures), file=sys.stderr)
        return 1
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
