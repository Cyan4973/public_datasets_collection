#!/usr/bin/env python3
"""Resolve the pinned product list (sources.tsv) for this recipe.

Author-time tool, documented for reproducibility; download/build/verify only
consume the committed sources.tsv. Network I/O goes through curl.

Steps:
  1. fetch miscellaneous/vl1_catalog.csv, vl2_catalog.csv, the bundle MD5
     manifest urn-nasa-pds-vl_image_raw.md5 and data_raw/collection_data_raw_inventory.csv
  2. apply vlcam.classify() to every catalog row (broadband BB1-BB4 high-resolution
     singlets, minus rescan-dominated and missing-scan-dominated products)
  3. fetch the 19 data_raw/lander_<L>/<c>xxx/ IIS directory listings for file sizes
  4. join with the bundle MD5 manifest and write sources.tsv (lander, catalog order)

Usage: python3 discover.py <scratch_dir>
"""
from __future__ import annotations

import collections
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "scripts"))
import vlcam  # noqa: E402


def curl(url: str, out: Path) -> Path:
    if not out.exists():
        subprocess.run(["curl", "-sfL", "--retry", "5", "--max-time", "300", "-o", str(out), url], check=True)
    return out


def main() -> int:
    scratch = Path(sys.argv[1])
    scratch.mkdir(parents=True, exist_ok=True)
    base = vlcam.BASE_URL
    md5_path = curl(f"{base}/urn-nasa-pds-vl_image_raw.md5", scratch / "bundle.md5")
    inv_path = curl(f"{base}/data_raw/collection_data_raw_inventory.csv", scratch / "inventory.csv")
    md5 = {}
    for line in md5_path.read_text(encoding="ascii").splitlines():
        if line.strip():
            digest, rel = line.split(None, 1)
            md5[rel.strip().replace("\\", "/")] = digest.lower()
    inventory = {ln.split(",")[1].split("::")[0] for ln in inv_path.read_text().splitlines() if ln.startswith("P,")}

    selected = []
    reasons = collections.Counter()
    for lander in ("1", "2"):
        cat = curl(f"{base}/miscellaneous/vl{lander}_catalog.csv", scratch / f"vl{lander}_catalog.csv")
        for row in vlcam.parse_catalog(cat):
            reason = vlcam.classify(row)
            reasons[(lander, reason)] += 1
            if reason == "keep":
                if row["lander"] != lander:
                    raise SystemExit(f"lander mismatch {row['file_name']}")
                selected.append(row)
    print("classification:", dict(reasons))

    sizes = {}
    for lander in ("1", "2"):
        listing = curl(f"{base}/data_raw/lander_{lander}/", scratch / f"lander_{lander}.html").read_text()
        for sub in sorted(set(re.findall(rf'data_raw/lander_{lander}/([a-z]xxx)/"', listing))):
            page = curl(f"{base}/data_raw/lander_{lander}/{sub}/", scratch / f"lander_{lander}_{sub}.html").read_text()
            for size, name in re.findall(r"\s(\d+) <A HREF=\"[^\"]*/([^/\"]+)\">", page):
                sizes[f"data_raw/lander_{lander}/{sub}/{name}"] = int(size)

    out = ["\t".join(vlcam.SOURCE_COLUMNS)]
    for row in selected:
        lander = row["lander"]
        img_url = vlcam.image_url(lander, row["file_name"], "img")
        xml_url = vlcam.image_url(lander, row["file_name"], "xml")
        img_rel = img_url[len(base) + 1:]
        xml_rel = xml_url[len(base) + 1:]
        if row["logical_identifier"] not in inventory:
            raise SystemExit(f"{row['logical_identifier']} not in data_raw inventory")
        img_size = sizes[img_rel]
        n = vlcam.expected_samples(row)
        if img_size < vlcam.LINES * 2:
            raise SystemExit(f"{img_rel}: implausible size {img_size}")
        out.append("\t".join([
            lander, row["file_name"], row["logical_identifier"], row["camera"], row["diode"],
            row["start_time"], row["sol_number"], str(n), row["rescan_total_samples"], row["missing_scans"],
            img_url, str(img_size), md5[img_rel], xml_url, str(sizes[xml_rel]), md5[xml_rel],
        ]))
    (HERE / "sources.tsv").write_text("\n".join(out) + "\n", encoding="ascii")
    tot_img = sum(int(l.split("\t")[11]) for l in out[1:])
    tot_xml = sum(int(l.split("\t")[14]) for l in out[1:])
    print(f"selected={len(out) - 1} img_bytes={tot_img} xml_bytes={tot_xml}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
