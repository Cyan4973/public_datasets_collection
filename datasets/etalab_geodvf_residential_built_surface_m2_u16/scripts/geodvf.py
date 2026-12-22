#!/usr/bin/env python3
"""Etalab geo-DVF per-département files -> uint16 residential floor-area samples.

Subcommands
  discover        --listing-dir DIR --out TSV     (discover.sh) build sources.tsv
  check-api       --api JSON                      licence (lov2) check
  check-listings  --listing-dir DIR --sources TSV directory listings == sources.tsv
  validate        --file F --size N --md5 HEX --dep DEP
  build           --data-root DIR --recipe-dir DIR

Pure standard library.  Build rules (re-implemented independently in
verify_geodvf.py):
  * one sample per published file 2025-12/csv/<YEAR>/departements/<DEP>.csv.gz
    (years 2021-2025, the 97 départements DVF covers), rows in native order
    (the per-parcel / per-disposition repeats of a local are kept);
  * keep rows with type_local 'Appartement' (code_type_local 2) or 'Maison'
    (code_type_local 1); every other row is not used;
  * surface_reelle_bati '' -> missing (dropped, counted; fatal above 1% of a
    year's residential rows); otherwise it must be a plain digit string and
    0 < v <= 65535 -- a decimal, sign, text, zero or overflow is fatal; values
    are never clamped or rounded;
  * every row's code_departement must equal the file's département and every
    date_mutation must lie in the file's year; malformed rows are fatal.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "etalab_geodvf_residential_built_surface_m2_u16"
SERIES_ID = "residential_built_surface_m2_u16"
DELIVERY = "2025-12"
YEARS = (2021, 2022, 2023, 2024, 2025)
BASE_URL = "https://files.data.gouv.fr/geo-dvf/%s/csv/" % DELIVERY
HEADER = [
    "id_mutation", "date_mutation", "numero_disposition", "nature_mutation", "valeur_fonciere",
    "adresse_numero", "adresse_suffixe", "adresse_nom_voie", "adresse_code_voie", "code_postal",
    "code_commune", "nom_commune", "code_departement", "ancien_code_commune", "ancien_nom_commune",
    "id_parcelle", "ancien_id_parcelle", "numero_volume", "lot1_numero", "lot1_surface_carrez",
    "lot2_numero", "lot2_surface_carrez", "lot3_numero", "lot3_surface_carrez", "lot4_numero",
    "lot4_surface_carrez", "lot5_numero", "lot5_surface_carrez", "nombre_lots", "code_type_local",
    "type_local", "surface_reelle_bati", "nombre_pieces_principales", "code_nature_culture",
    "nature_culture", "code_nature_culture_speciale", "nature_culture_speciale", "surface_terrain",
    "longitude", "latitude",
]
RESIDENTIAL = {"Maison": "1", "Appartement": "2"}
DIGITS = re.compile(r"[0-9]+\Z")
DEP_RE = re.compile(r"(0[1-9]|[1-8][0-9]|9[0-5]|2A|2B|97[1-6])\Z")
SOURCES_COLS = ["year", "departement", "url", "size_bytes", "md5"]
MAX_EMPTY_FRACTION = 0.01
MIN_SAMPLE_VALUES = 500
MIN_SAMPLE_DISTINCT = 20
MIN_DEPS_PER_YEAR = 90
DATASET_API_LICENSE = "lov2"
csv.field_size_limit(1 << 24)


def die(msg: str) -> None:
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def read_sources(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != SOURCES_COLS:
            die("unexpected sources.tsv header %r" % header)
        rows = [dict(zip(header, line.rstrip("\n").split("\t"))) for line in fh if line.strip()]
    for r in rows:
        r["year"] = int(r["year"])
        r["size_bytes"] = int(r["size_bytes"])
    return rows


def local_path(dl: Path, row: dict) -> Path:
    return dl / str(row["year"]) / ("%s.csv.gz" % row["departement"])


def parse_listing(html: str, year: int) -> list[tuple[str, int]]:
    pat = re.compile(r'<a href="/geo-dvf/%s/csv/%d/departements/([^"/]+)\.csv\.gz">[^<]*</a></td>\s*<td>(\d+)</td>'
                     % (re.escape(DELIVERY), year))
    out = [(m.group(1), int(m.group(2))) for m in pat.finditer(html)]
    hrefs = re.findall(r'href="[^"]*\.csv\.gz"', html)
    if len(hrefs) != len(out):
        die("listing %d: %d .csv.gz links but %d parsed rows" % (year, len(hrefs), len(out)))
    for dep, _ in out:
        if not DEP_RE.match(dep):
            die("listing %d: unexpected département file %r" % (year, dep))
    return out


def cmd_discover(args) -> None:
    d = Path(args.listing_dir)
    rows = []
    for year in YEARS:
        listing = parse_listing((d / ("list_%d.html" % year)).read_text(encoding="utf-8"), year)
        xml = (d / ("s3_%d.xml" % year)).read_text(encoding="utf-8")
        if "<IsTruncated>false</IsTruncated>" not in xml:
            die("S3 listing %d truncated" % year)
        s3 = {}
        for m in re.finditer(r"<Key>%s/csv/%d/departements/([^<]+)\.csv\.gz</Key>.*?<ETag>(?:&quot;|\")([0-9a-f]+)(?:-\d+)?(?:&quot;|\")</ETag><Size>(\d+)</Size>"
                             % (re.escape(DELIVERY), year), xml):
            s3[m.group(1)] = (m.group(2), int(m.group(3)))
        if set(s3) != {dep for dep, _ in listing}:
            die("year %d: S3 keys and HTML listing disagree" % year)
        for dep, size in listing:
            md5, s3size = s3[dep]
            if s3size != size or len(md5) != 32:
                die("year %d dep %s: size/etag mismatch" % (year, dep))
            rows.append((year, dep, "%s%d/departements/%s.csv.gz" % (BASE_URL, year, dep), size, md5))
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(SOURCES_COLS) + "\n")
        for r in rows:
            fh.write("%d\t%s\t%s\t%d\t%s\n" % r)
    print("wrote %d rows, %d bytes" % (len(rows), sum(r[3] for r in rows)))


def cmd_check_api(args) -> None:
    try:
        doc = json.loads(Path(args.api).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        die("dataset API record is not JSON: %s" % exc)
    if doc.get("license") != DATASET_API_LICENSE:
        die("dataset licence is %r, expected %r" % (doc.get("license"), DATASET_API_LICENSE))
    print("licence ok: %s (%s)" % (doc.get("license"), doc.get("title")))
    for res in doc.get("resources", []):
        if "files.data.gouv.fr/geo-dvf" in (res.get("url") or ""):
            print("note: per-geography tree listed as %r -> %s" % (res.get("title"), res.get("url")))


def cmd_check_listings(args) -> None:
    d = Path(args.listing_dir)
    pinned: dict[int, list[tuple[str, int]]] = {}
    for r in read_sources(Path(args.sources)):
        pinned.setdefault(r["year"], []).append((r["departement"], r["size_bytes"]))
    if sorted(pinned) != list(YEARS):
        die("sources.tsv years %r != %r" % (sorted(pinned), YEARS))
    for year in YEARS:
        listing = parse_listing((d / ("list_%d.html" % year)).read_text(encoding="utf-8"), year)
        if len(listing) < MIN_DEPS_PER_YEAR:
            die("listing %d has only %d files" % (year, len(listing)))
        if sorted(listing) != sorted(pinned[year]):
            a, b = set(listing), set(pinned[year])
            die("year %d: live listing differs from sources.tsv (only live: %s; only pinned: %s)"
                % (year, sorted(a - b)[:10], sorted(b - a)[:10]))
        print("listing %d: %d département files match sources.tsv" % (year, len(listing)))


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_validate(args) -> None:
    path = Path(args.file)
    size = path.stat().st_size
    if size != args.size:
        die("%s: size %d != pinned %d" % (path, size, args.size))
    digest = md5_file(path)
    if digest != args.md5:
        die("%s: md5 %s != pinned %s" % (path, digest, args.md5))
    try:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
            rdr = csv.reader(fh)
            head = next(rdr)
            first = next(rdr, None)
    except (OSError, UnicodeDecodeError, StopIteration, csv.Error) as exc:
        die("%s: not a readable gzip UTF-8 CSV: %s" % (path, exc))
    if head != HEADER:
        die("%s: CSV header differs from the pinned geo-DVF 40-column schema: %r" % (path, head[:8]))
    if first is None or len(first) != 40 or first[12] != args.dep:
        die("%s: first data row missing or not département %s" % (path, args.dep))


def parse_file(path: Path, year: int, dep: str) -> dict:
    vals: list[int] = []
    rows = n_maison = n_appart = empty = 0
    prefix = "%d-" % year
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != HEADER:
            die("%s: header mismatch" % path)
        for rowno, row in enumerate(reader, start=1):
            if None in row or None in row.values():
                die("%s row %d: malformed (field count != 40)" % (path, rowno))
            rows += 1
            if row["code_departement"] != dep:
                die("%s row %d: code_departement %r in file of %s" % (path, rowno, row["code_departement"], dep))
            if not row["date_mutation"].startswith(prefix):
                die("%s row %d: date_mutation %r outside %d" % (path, rowno, row["date_mutation"], year))
            t = row["type_local"]
            if t not in RESIDENTIAL:
                continue
            if row["code_type_local"] != RESIDENTIAL[t]:
                die("%s row %d: type_local %r with code_type_local %r" % (path, rowno, t, row["code_type_local"]))
            if t == "Maison":
                n_maison += 1
            else:
                n_appart += 1
            s = row["surface_reelle_bati"]
            if s == "":
                empty += 1
                continue
            if not DIGITS.match(s):
                die("%s row %d: surface_reelle_bati %r is not an integer string" % (path, rowno, s))
            v = int(s)
            if not 0 < v <= 65535:
                die("%s row %d: surface_reelle_bati %d outside 1..65535" % (path, rowno, v))
            vals.append(v)
    return {"values": vals, "rows": rows, "maison": n_maison, "appartement": n_appart, "empty": empty}


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    recipe_dir = Path(args.recipe_dir)
    sources = read_sources(recipe_dir / "sources.tsv")
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows = []
    years: dict[str, dict] = {}
    for src in sources:
        year, dep = src["year"], src["departement"]
        path = local_path(dl, src)
        if not path.is_file() or path.stat().st_size != src["size_bytes"]:
            die("missing or incomplete download %s; run download.sh" % path)
        p = parse_file(path, year, dep)
        vals = p["values"]
        if len(vals) < MIN_SAMPLE_VALUES:
            die("%d/%s: only %d values" % (year, dep, len(vals)))
        distinct = len(set(vals))
        if distinct < MIN_SAMPLE_DISTINCT:
            die("%d/%s: only %d distinct values" % (year, dep, distinct))
        data = struct.pack("<%dH" % len(vals), *vals)
        name = "%d_%s.bin" % (year, dep)
        (out_dir / name).write_bytes(data)
        stored = struct.unpack("<%dH" % len(vals), data)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": "samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, name),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "year": year,
            "code_departement": dep,
            "source_url": src["url"],
            "source_md5": src["md5"],
            "source_rows": p["rows"],
            "residential_rows": p["maison"] + p["appartement"],
            "maison_rows": p["maison"],
            "appartement_rows": p["appartement"],
            "empty_surface_dropped": p["empty"],
            "min": min(stored),
            "max": max(stored),
            "distinct_values": distinct,
            "values_above_255": sum(1 for v in stored if v > 255),
            "consecutive_repeats": sum(1 for i in range(1, len(stored)) if stored[i] == stored[i - 1]),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        y = years.setdefault(str(year), {"files": 0, "rows": 0, "residential_rows": 0, "values": 0,
                                         "empty_dropped": 0, "departements": []})
        y["files"] += 1
        y["rows"] += p["rows"]
        y["residential_rows"] += p["maison"] + p["appartement"]
        y["values"] += len(vals)
        y["empty_dropped"] += p["empty"]
        y["departements"].append(dep)
    for year, y in sorted(years.items()):
        if y["files"] < MIN_DEPS_PER_YEAR:
            die("%s: only %d département files" % (year, y["files"]))
        if y["empty_dropped"] > MAX_EMPTY_FRACTION * y["residential_rows"]:
            die("%s: %d empty surfaces among %d residential rows (cap %.0f%%)"
                % (year, y["empty_dropped"], y["residential_rows"], 100 * MAX_EMPTY_FRACTION))
        print("%s: %d files, %d rows, %d residential, %d values, %d empty dropped"
              % (year, y["files"], y["rows"], y["residential_rows"], y["values"], y["empty_dropped"]), flush=True)
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID, "delivery": DELIVERY, "years": years,
        "sample_count": len(index_rows), "total_values": sum(counts), "total_size_bytes": 2 * sum(counts),
        "median_values": counts[len(counts) // 2], "min_values": counts[0],
        "max_value": max(r["max"] for r in index_rows),
        "values_above_255": sum(r["values_above_255"] for r in index_rows),
        "consecutive_repeats": sum(r["consecutive_repeats"] for r in index_rows),
    }
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("samples=%d values=%d bytes=%d median=%d min=%d max_value=%d above255=%d repeats=%d" % (
        summary["sample_count"], summary["total_values"], summary["total_size_bytes"], summary["median_values"],
        summary["min_values"], summary["max_value"], summary["values_above_255"], summary["consecutive_repeats"]))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("discover")
    p.add_argument("--listing-dir", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-api")
    p.add_argument("--api", required=True)
    p = sub.add_parser("check-listings")
    p.add_argument("--listing-dir", required=True)
    p.add_argument("--sources", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--md5", required=True)
    p.add_argument("--dep", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    {"discover": cmd_discover, "check-api": cmd_check_api, "check-listings": cmd_check_listings,
     "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
