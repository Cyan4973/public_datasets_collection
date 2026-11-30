#!/usr/bin/env python3
"""Authoring-time helpers for scripts/discover.sh (no network access here).

    select_plan.py candidates REGIONS_TSV OUT_DIR   -> candidates.tsv on stdout
    select_plan.py first-tile HEADER_FILE           -> smallest IFD0 tile offset
    select_plan.py choose REGIONS_TSV OUT_DIR       -> sources.tsv on stdout
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fc_cog  # noqa: E402

S3_PREFIX = "s3://dea-public-data/"
HTTPS_PREFIX = "https://dea-public-data.s3.ap-southeast-2.amazonaws.com/"
PER_REGION = 4
MAX_OVERVIEW_NODATA = 0.45
MAX_PRIMARY_BYTES = 1_000_000_000
CAND_COLS = ["region", "title", "datetime", "region_code", "wrs_path", "wrs_row", "cloud_cover",
             "fmask_water", "fmask_cloud_shadow", "height", "width", "base_url"]


def regions(path: str) -> list[tuple[str, list[float]]]:
    rows = csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t")
    return [(r["region"], [float(v) for v in r["bbox"].split(",")]) for r in rows]


def candidates(regions_tsv: str, out: Path) -> None:
    w = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    w.writerow(CAND_COLS)
    used: set[str] = set()
    for region, (x0, y0, x1, y1) in regions(regions_tsv):
        feats = []
        for page in sorted((out / "stac").glob(f"{region}.*.json")):
            d = json.loads(page.read_text())
            if d.get("numberMatched", 0) > len(d["features"]):
                raise SystemExit(f"{page.name}: truncated page ({len(d['features'])} of {d['numberMatched']})")
            feats += d["features"]
        keep = []
        for f in feats:
            p = f["properties"]
            bx0, by0, bx1, by1 = f["bbox"]
            cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
            if not (p["platform"] == "landsat-8" and p["odc:dataset_version"] == "2.5.1"
                    and p["dea:dataset_maturity"] == "final" and p["eo:cloud_cover"] < 2
                    and p["fmask:water"] < 1 and x0 <= cx <= x1 and y0 <= cy <= y1):
                continue
            href = f["assets"]["pv"]["href"]
            assert href.startswith(S3_PREFIX) and href.endswith("_pv.tif"), href
            base = HTTPS_PREFIX + href[len(S3_PREFIX):-len("_pv.tif")]
            score = p["eo:cloud_cover"] + p["fmask:water"] + p.get("fmask:cloud_shadow", 0.0)
            keep.append((score, p["title"], p, base))
        keep.sort(key=lambda k: (k[0], k[1]))
        seen: set[str] = set()
        n = 0
        for score, title, p, base in keep:
            rc = p["odc:region_code"]
            if rc in seen or rc in used:
                continue
            seen.add(rc)
            h, wd = p["proj:shape"]
            w.writerow([region, title, p["datetime"], rc, p["landsat:wrs_path"], p["landsat:wrs_row"],
                        f"{p['eo:cloud_cover']:.4f}", f"{p['fmask:water']:.4f}",
                        f"{p.get('fmask:cloud_shadow', 0.0):.4f}", h, wd, base])
            n += 1
            if n == PER_REGION:
                break
        used |= seen
        print(f"region={region} stac_items={len(feats)} eligible={len(keep)} candidates={n}", file=sys.stderr)


def first_tile(header: str) -> None:
    data = Path(header).read_bytes()
    lay = fc_cog.layout(data, 0, check_ranges=False)
    print(min(lay["offsets"]))  # type: ignore[arg-type]


def choose(regions_tsv: str, out: Path) -> None:
    cands = list(csv.DictReader(open(out / "candidates.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    cols = ["region", "title", "datetime", "region_code", "cloud_cover", "fmask_water", "overview_nodata_share",
            "height", "width"] + [f"{b}_{k}" for b in ("pv", "npv", "bs") for k in ("size", "sha1")] + ["base_url"]
    w = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    w.writerow(cols)
    total = 0
    for region, _ in regions(regions_tsv):
        best = None
        for c in (c for c in cands if c["region"] == region):
            prefix = (out / "probe" / f"{c['title']}_pv.prefix").read_bytes()
            full = fc_cog.layout(prefix, 0, check_ranges=False)
            if (full["width"], full["height"]) != (int(c["width"]), int(c["height"])):
                raise SystemExit(f"{c['title']}: TIFF size disagrees with STAC proj:shape")
            ow, oh, ov = fc_cog.decode(prefix, 1)
            share = ov.count(fc_cog.NODATA) / len(ov)
            print(f"{c['title']} region={region} overview={ow}x{oh} nodata_share={share:.4f}", file=sys.stderr)
            if share <= MAX_OVERVIEW_NODATA and (best is None or share < best[0]):
                best = (share, c)
        if best is None:
            raise SystemExit(f"region {region}: no candidate under the nodata limit")
        share, c = best
        title = c["title"]
        sha = {}
        for line in (out / "probe" / f"{title}.sha1").read_text().splitlines():
            digest, name = line.split("\t") if "\t" in line else line.split(None, 1)
            sha[name.strip()] = digest.strip()
        sizes = dict(line.split("\t") for line in (out / "probe" / f"{title}.sizes").read_text().splitlines())
        row = [region, title, c["datetime"], c["region_code"], c["cloud_cover"], c["fmask_water"], f"{share:.4f}",
               c["height"], c["width"]]
        for b in ("pv", "npv", "bs"):
            row += [sizes[b], sha[f"{title}_{b}.tif"]]
        row.append(c["base_url"])
        w.writerow(row)
        total += 3 * int(c["height"]) * int(c["width"])
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"selected primary bytes {total} exceed the cap")
    print(f"selected primary_bytes={total}", file=sys.stderr)


def main() -> None:
    cmd = sys.argv[1]
    if cmd == "candidates":
        candidates(sys.argv[2], Path(sys.argv[3]))
    elif cmd == "first-tile":
        first_tile(sys.argv[2])
    elif cmd == "choose":
        choose(sys.argv[2], Path(sys.argv[3]))
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
