#!/usr/bin/env python3
"""Independent re-derivation of every emitted Viking Lander image sample.

Does not import vlcam: the catalogs are parsed with the csv module, labels with
regular expressions, and the selection/exclusion rules are re-implemented here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_viking_lander_camera_broadband_highres_u8"
SERIES_ID = "vl_broadband_highres_dn_u8"
LINES = 512
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def catalog_selection(path: Path) -> list[tuple[str, str]]:
    keep = []
    with open(path, newline="", encoding="ascii") as fh:
        for rec in csv.reader(fh, skipinitialspace=True):
            if not rec:
                continue
            rec = [x.strip() for x in rec[:20]] + [",".join(rec[20:]).strip()]
            (lander, fname, target, diode, ptype, a0, a1, interval, rescan, missing) = (
                rec[3], rec[2], rec[6], rec[10], rec[11], float(rec[12]), float(rec[13]), rec[15],
                int(rec[17]), int(rec[18]))
            if diode not in {"bb1", "bb2", "bb3", "bb4"} or ptype != "high_resolution_singlet":
                continue
            if target != "Mars" or interval != "0.04":
                continue
            steps = int(round((a1 - a0) / 0.04)) + 1
            expected = steps + max(rescan - 1, 0)
            if 4 * rescan > expected:          # rescan > 25% of samples
                continue
            if 2 * missing > steps:            # missing scans > 50% of commanded steps
                continue
            keep.append((lander, fname))
    return keep


def label_layout(text: str) -> dict:
    arr = re.search(r"<Array_2D_Image>(.*?)</Array_2D_Image>", text, re.S).group(1)
    tab = re.search(r"<Table_Binary>(.*?)</Table_Binary>", text, re.S).group(1)
    axes = dict(re.findall(r"<axis_name>(\w+)</axis_name>\s*<elements>(\d+)</elements>", arr))
    return {
        "image_offset": int(re.search(r'<offset unit="byte">(\d+)</offset>', arr).group(1)),
        "hist_offset": int(re.search(r'<offset unit="byte">(\d+)</offset>', tab).group(1)),
        "data_type": re.search(r"<data_type>(\w+)</data_type>", arr).group(1),
        "lines": int(axes["Line"]),
        "samples": int(axes["Sample"]),
        "file_name": re.search(r"<file_name>([^<]+)</file_name>", text).group(1).strip(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    args = ap.parse_args()
    data_dir, recipe = args.data_dir, args.recipe_dir
    dl = data_dir / "downloads" / DATASET_ID

    src_lines = (recipe / "sources.tsv").read_text(encoding="ascii").splitlines()
    hdr = src_lines[0].split("\t")
    sources = [dict(zip(hdr, ln.split("\t"))) for ln in src_lines[1:] if ln]
    selection = catalog_selection(dl / "meta" / "vl1_catalog.csv") + catalog_selection(dl / "meta" / "vl2_catalog.csv")
    if selection != [(s["lander"], s["file_name"]) for s in sources]:
        raise SystemExit("FAIL selection re-derived with csv parser differs from sources.tsv")

    index_rows = [json.loads(l) for l in (data_dir / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    by_path = {}
    for r in index_rows:
        for k in REQUIRED:
            if k not in r:
                raise SystemExit(f"FAIL index row lacks {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            raise SystemExit(f"FAIL index row type fields: {r['sample_path']}")
        by_path[r["sample_path"]] = r

    agg = [0] * 256
    expected_paths = []
    excluded = []
    total = 0
    for s in sources:
        stem = s["file_name"][:-4]
        d = dl / "data_raw" / f"lander_{s['lander']}" / f"{stem[2]}xxx"
        raw = (d / f"{stem}.img").read_bytes()
        if hashlib.md5(raw).hexdigest() != s["img_md5"]:
            raise SystemExit(f"FAIL {stem}.img MD5")
        lay = label_layout((d / f"{stem}.xml").read_text(encoding="utf-8"))
        if lay["file_name"] != s["file_name"] or lay["data_type"] != "UnsignedByte" or lay["lines"] != LINES:
            raise SystemExit(f"FAIL {stem} label layout {lay}")
        n = lay["samples"]
        if lay["image_offset"] + LINES * n != len(raw):
            raise SystemExit(f"FAIL {stem} image does not end at EOF")
        img = raw[lay["image_offset"]:]
        hist = [img.count(v.to_bytes(1, "little")) for v in range(256)]
        embedded = list(struct.unpack(">256i", raw[lay["hist_offset"]:lay["hist_offset"] + 1024]))
        dominant = max(hist) / len(img)
        distinct = sum(1 for c in hist if c)
        if dominant > 0.80 or distinct < 8:
            excluded.append(stem)
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.u8"
        expected_paths.append(rel)
        row = by_path.get(rel)
        if row is None:
            raise SystemExit(f"FAIL missing index row for {rel}")
        sample = (data_dir / rel).read_bytes()
        if sample != img:
            raise SystemExit(f"FAIL sample bytes differ from re-derived image: {rel}")
        if row["sample_size_bytes"] != len(img) or row["value_count"] != len(img) or row["sample_shape"] != [LINES, n]:
            raise SystemExit(f"FAIL index sizes for {rel}")
        if row["histogram_match"] != (embedded == hist):
            raise SystemExit(f"FAIL histogram_match flag for {rel}")
        if row["non_multiple_of_4"] != sum(c for v, c in enumerate(hist) if v % 4):
            raise SystemExit(f"FAIL non_multiple_of_4 count for {rel}")
        if distinct < 2:
            raise SystemExit(f"FAIL constant sample {rel}")
        for v in range(256):
            agg[v] += hist[v]
        total += len(img)

    if sorted(expected_paths) != sorted(by_path):
        raise SystemExit("FAIL index rows differ from re-derived emitted set")
    on_disk = sorted(f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (data_dir / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(expected_paths):
        raise SystemExit("FAIL sample directory holds unexpected files")

    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [x for x in manifest["series"] if x["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(expected_paths) or series[0]["total_size_bytes"] != total:
        raise SystemExit(f"FAIL manifest counts (realized samples={len(expected_paths)} bytes={total})")

    distinct_all = sum(1 for c in agg if c)
    non4 = sum(c for v, c in enumerate(agg) if v % 4)
    if distinct_all < 32 or max(agg) > 0.5 * total:
        raise SystemExit(f"FAIL degenerate aggregate histogram distinct={distinct_all}")
    sizes = sorted(r["value_count"] for r in index_rows)
    if total < 100_000 or sizes[len(sizes) // 2] < 1000:
        raise SystemExit("FAIL below acceptance floor")
    print(f"verify_ok samples={len(expected_paths)} excluded={len(excluded)} total_bytes={total}"
          f" median_values={sizes[len(sizes) // 2]} distinct_values={distinct_all} non_multiple_of_4={non4}"
          f" zero_fraction={agg[0] / total:.5f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
