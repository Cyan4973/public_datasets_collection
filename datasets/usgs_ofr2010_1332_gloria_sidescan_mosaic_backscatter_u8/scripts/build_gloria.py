#!/usr/bin/env python3
"""Validate and build the GLORIA 50 m quadrangle backscatter samples.

  build_gloria.py validate ZIP SHEET
      semantic check used by download.sh: the zip holds exactly one
      <SHEET>.tif that decodes as II/8-bit/1-sample/uncompressed/BlackIsZero
      strips, and <SHEET>-meta.txt carries the product semantics.
  build_gloria.py build RECIPE_DIR DATA_DIR
      decode every pinned sheet, apply the fill rule, write samples + index.
Run with python3 -I. The zips are read in memory; nothing is extracted.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gloria_tiff  # noqa: E402

DATASET_ID = "usgs_ofr2010_1332_gloria_sidescan_mosaic_backscatter_u8"
SERIES_ID = "gloria_backscatter_dn_u8"
FILL_VALUE = 255
MAX_FILL_SHARE = 0.30
META_PHRASE = "normalized to an 8-bit data range (0-255)"


def read_sheets(recipe_dir: str) -> list[dict]:
    with open(os.path.join(recipe_dir, "sheets.tsv"), newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    keys = [(r["region"], r["sheet"]) for r in rows]
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        raise SystemExit("sheets.tsv must be unique and sorted by (region, sheet)")
    for r in rows:
        if not re.fullmatch(r"[a-z0-9]+_q\d\d", r["sheet"]) or not re.fullmatch(r"[a-z0-9_]+", r["region"]):
            raise SystemExit(f"unexpected sheet name {r['region']}/{r['sheet']}")
    return rows


def check_metadata(zip_path: str, sheet: str) -> dict:
    with zipfile.ZipFile(zip_path) as archive:
        names = [i.filename for i in archive.infolist()]
        meta_name = sheet + "-meta.txt"
        if names.count(meta_name) != 1:
            raise gloria_tiff.TiffError(f"{zip_path}: missing {meta_name}")
        text = archive.read(meta_name).decode("latin-1")
    title = re.search(r"Title: ([^\r\n]*)", text)
    if not title or "GLORIA" not in title.group(1) or not re.search(r"\b50 ?m\b", title.group(1)):
        raise gloria_tiff.TiffError(f"{zip_path}: metadata title is not a 50 m GLORIA mosaic")
    if not title.group(1).upper().startswith(sheet.upper() + ".TIF"):
        raise gloria_tiff.TiffError(f"{zip_path}: metadata title names another sheet")
    if META_PHRASE not in text:
        raise gloria_tiff.TiffError(f"{zip_path}: metadata lacks the 8-bit normalization statement")
    if "Public domain" not in text:
        raise gloria_tiff.TiffError(f"{zip_path}: metadata lacks the public-domain Use_Constraints")
    dates = re.search(r"Beginning_Date: ([^\r\n]*)", text)
    return {"title": title.group(1).strip(), "beginning_dates": dates.group(1).strip() if dates else ""}


def decode_sheet(zip_path: str, sheet: str) -> dict:
    facts = gloria_tiff.decode(gloria_tiff.read_sheet_tif(zip_path, sheet))
    facts.update(check_metadata(zip_path, sheet))
    return facts


def cmd_validate(zip_path: str, sheet: str) -> int:
    facts = decode_sheet(zip_path, sheet)
    pixels = facts.pop("pixels")
    fill = pixels.count(FILL_VALUE) / len(pixels)
    print(f"valid {sheet} {facts['width']}x{facts['height']} rps={facts['rows_per_strip']} fill255={fill:.4f}")
    return 0


def cmd_build(recipe_dir: str, data_dir: str) -> int:
    downloads = os.path.join(data_dir, "downloads", DATASET_ID)
    samples_rel = os.path.join("samples", DATASET_ID, SERIES_ID)
    samples_dir = os.path.join(data_dir, samples_rel)
    index_dir = os.path.join(data_dir, "index", DATASET_ID)
    filtered_dir = os.path.join(data_dir, "filtered", DATASET_ID)
    for d in (samples_dir, index_dir, filtered_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(samples_dir):
        os.remove(os.path.join(samples_dir, name))
    rows = read_sheets(recipe_dir)
    index_rows, report = [], []
    for r in rows:
        zip_path = os.path.join(downloads, r["region"], r["sheet"] + ".zip")
        if os.path.getsize(zip_path) != int(r["size_bytes"]):
            raise SystemExit(f"{zip_path}: size differs from sheets.tsv")
        facts = decode_sheet(zip_path, r["sheet"])
        pixels = facts.pop("pixels")
        hist = gloria_tiff.histogram(pixels)
        n = len(pixels)
        fill = hist[FILL_VALUE] / n
        entry = {"region": r["region"], "sheet": r["sheet"], "width": facts["width"], "height": facts["height"],
                 "rows_per_strip": facts["rows_per_strip"], "fill255_share": round(fill, 6),
                 "zero_share": round(hist[0] / n, 6), "distinct_values": sum(1 for c in hist if c),
                 "max_value_share": round(max(hist) / n, 6), "title": facts["title"],
                 "beginning_dates": facts["beginning_dates"]}
        if fill > MAX_FILL_SHARE:
            entry["kept"] = False
            entry["reason"] = f"fill255_share {fill:.4f} > {MAX_FILL_SHARE}"
            report.append(entry)
            print(f"drop {r['region']}/{r['sheet']} {entry['reason']}", flush=True)
            continue
        if entry["distinct_values"] < 16:
            raise SystemExit(f"{r['sheet']}: only {entry['distinct_values']} distinct values")
        name = f"{r['region']}__{r['sheet']}.u8"
        with open(os.path.join(samples_dir, name), "wb") as fh:
            fh.write(pixels)
        entry["kept"] = True
        entry["sha256"] = hashlib.sha256(pixels).hexdigest()
        report.append(entry)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": os.path.join(samples_rel, name),
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": n, "value_count": n, "sample_shape": [facts["height"], facts["width"]],
            "sample_axes": ["raster_row_as_stored", "raster_column_as_stored"], "region": r["region"], "sheet": r["sheet"],
            "source_url": r["url"], "fill_value": FILL_VALUE, "fill255_share": entry["fill255_share"],
            "min": min(v for v in range(256) if hist[v]), "max": max(v for v in range(256) if hist[v]),
            "sha256": entry["sha256"],
        })
        print(f"keep {r['region']}/{r['sheet']} {facts['width']}x{facts['height']} fill255={fill:.4f} "
              f"distinct={entry['distinct_values']}", flush=True)
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {"candidates": len(rows), "kept": len(index_rows), "dropped": len(rows) - len(index_rows),
               "kept_regions": sorted({row["region"] for row in index_rows}),
               "total_bytes": sum(row["sample_size_bytes"] for row in index_rows), "max_fill_share": MAX_FILL_SHARE,
               "sheets": report}
    with open(os.path.join(filtered_dir, "build_report.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"built candidates={summary['candidates']} kept={summary['kept']} dropped={summary['dropped']} "
          f"regions={len(summary['kept_regions'])} bytes={summary['total_bytes']}")
    if not index_rows:
        raise SystemExit("no sheets kept")
    return 0


def main() -> int:
    if len(sys.argv) == 4 and sys.argv[1] == "validate":
        return cmd_validate(sys.argv[2], sys.argv[3])
    if len(sys.argv) == 4 and sys.argv[1] == "build":
        return cmd_build(sys.argv[2], sys.argv[3])
    raise SystemExit(__doc__)


if __name__ == "__main__":
    raise SystemExit(main())
