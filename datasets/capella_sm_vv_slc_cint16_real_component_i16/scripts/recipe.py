#!/usr/bin/env python3
"""validate / build for capella_sm_vv_slc_cint16_real_component_i16 (pure stdlib)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capella_slc  # noqa: E402

DATASET_ID = "capella_sm_vv_slc_cint16_real_component_i16"
SERIES_ID = "capella_sm_vv_slc_real_i16"
PART = 8 * 1024 * 1024  # S3 multipart part size used by the bucket (verified on pinned ETags)
SW_RE = re.compile(r"^2\.6[1-4]\.\d+$")
SOURCE_COLS = ["ordinal", "name", "satellite", "size", "etag", "ifd_offset", "width", "height",
               "software_version", "scale_factor", "primary_bytes", "url"]
MAX_ZERO_FRACTION = 0.25  # exact-zero I values; larger means fill-dominated / degenerate


def read_sources(path):
    lines = [l.rstrip("\n").split("\t") for l in open(path, encoding="utf-8") if l.strip()]
    if lines[0] != SOURCE_COLS:
        raise SystemExit(f"unexpected sources.tsv header: {lines[0]}")
    rows = [dict(zip(SOURCE_COLS, l)) for l in lines[1:]]
    for r in rows:
        for k in ("size", "ifd_offset", "width", "height", "primary_bytes"):
            r[k] = int(r[k])
    return rows


def multipart_etag(path):
    digests = []
    with open(path, "rb") as fh:
        while True:
            b = fh.read(PART)
            if not b:
                break
            digests.append(hashlib.md5(b).digest())
    if len(digests) == 1:
        return digests[0].hex()
    return hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}"


def check_regime(src, lay):
    """Pinned geometry and the Capella JSON regime (SLC, stripmap, VV, CInt16, 2.61-2.64)."""
    meta = lay["meta"]
    img = meta.get("collect", {}).get("image", {})
    radar = meta.get("collect", {}).get("radar", {})
    errs = []
    if lay["ifd_offset"] != src["ifd_offset"]:
        errs.append(f"ifd_offset {lay['ifd_offset']} != pinned {src['ifd_offset']}")
    if (lay["width"], lay["height"]) != (src["width"], src["height"]):
        errs.append(f"size {lay['width']}x{lay['height']} != pinned {src['width']}x{src['height']}")
    if (lay["tile_w"], lay["tile_h"]) != (512, 512):
        errs.append(f"tile {lay['tile_w']}x{lay['tile_h']}")
    if meta.get("product_type") != "SLC":
        errs.append(f"product_type {meta.get('product_type')}")
    if meta.get("collect", {}).get("mode") != "stripmap":
        errs.append("mode not stripmap")
    if (radar.get("transmit_polarization"), radar.get("receive_polarization")) != ("V", "V"):
        errs.append("polarisation not VV")
    if img.get("data_type") != "CInt16":
        errs.append(f"data_type {img.get('data_type')}")
    if (img.get("rows"), img.get("columns")) != (lay["height"], lay["width"]):
        errs.append("JSON rows/columns != TIFF size")
    sw = str(meta.get("software_version", ""))
    if not SW_RE.match(sw) or sw != src["software_version"]:
        errs.append(f"software_version {sw} (pinned {src['software_version']})")
    plat = str(meta.get("collect", {}).get("platform", ""))
    if plat != "capella-" + str(int(src["satellite"][1:])):
        errs.append(f"platform {plat} != {src['satellite']}")
    if errs:
        raise SystemExit(f"{src['name']}: regime check failed: {'; '.join(errs)}")
    return meta


def tif_path(download_dir, src):
    return os.path.join(download_dir, src["name"] + ".tif")


def cmd_validate(args):
    srcs = read_sources(args.sources)
    for src in srcs:
        p = tif_path(args.download_dir, src)
        size = os.path.getsize(p)
        if size != src["size"]:
            raise SystemExit(f"{src['name']}: size {size} != {src['size']}")
        et = multipart_etag(p)
        if et != src["etag"]:
            raise SystemExit(f"{src['name']}: multipart ETag {et} != {src['etag']}")
        fh, lay = capella_slc.open_layout(p)
        check_regime(src, lay)
        # every tile offset/count must lie inside the file, before the IFD
        for off, cnt in zip(lay["offsets"], lay["counts"]):
            if off < 8 or cnt <= 0 or off + cnt > lay["ifd_offset"]:
                raise SystemExit(f"{src['name']}: tile outside data area")
        # inflate the first tile row and require non-degenerate pixels
        iband, cband, _ = next(capella_slc.iter_bands(fh, lay))
        st = capella_slc.band_stats(iband, cband)
        fh.close()
        if st["min"] == st["max"]:
            raise SystemExit(f"{src['name']}: first tile row is constant")
        print(f"valid {src['ordinal']} {src['name']} bytes={size} etag={et} {lay['width']}x{lay['height']} "
              f"sw={src['software_version']} first_band_I=[{st['min']},{st['max']}]")
    print(f"validated {len(srcs)} files, {sum(s['size'] for s in srcs)} bytes")


def cmd_build(args):
    srcs = read_sources(args.sources)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(args.data_root, "index", DATASET_ID)
    flt_dir = os.path.join(args.data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    expected = {src["name"] + ".i16" for src in srcs}
    for f in os.listdir(out_dir):
        if f not in expected:
            os.remove(os.path.join(out_dir, f))
    rows, metas = [], []
    for src in srcs:
        p = tif_path(args.download_dir, src)
        if os.path.getsize(p) != src["size"]:
            raise SystemExit(f"{src['name']}: local size mismatch")
        fh, lay = capella_slc.open_layout(p)
        meta = check_regime(src, lay)
        out = os.path.join(out_dir, src["name"] + ".i16")
        h = hashlib.sha256()
        agg = {"n": 0, "min": 1 << 20, "max": -(1 << 20), "i_zero": 0, "iq_zero": 0, "sum": 0, "sumsq": 0}
        with open(out + ".part", "wb") as o:
            for iband, cband, _rows in capella_slc.iter_bands(fh, lay):
                o.write(iband)
                h.update(iband)
                st = capella_slc.band_stats(iband, cband)
                for k in ("n", "i_zero", "iq_zero", "sum", "sumsq"):
                    agg[k] += st[k]
                agg["min"] = min(agg["min"], st["min"])
                agg["max"] = max(agg["max"], st["max"])
        fh.close()
        n = lay["width"] * lay["height"]
        if agg["n"] != n:
            raise SystemExit(f"{src['name']}: decoded {agg['n']} values, expected {n}")
        if agg["min"] == agg["max"]:
            raise SystemExit(f"{src['name']}: constant I plane")
        zf = agg["i_zero"] / n
        if zf > MAX_ZERO_FRACTION:
            raise SystemExit(f"{src['name']}: I zero fraction {zf:.4f} > {MAX_ZERO_FRACTION}")
        os.replace(out + ".part", out)
        mean = agg["sum"] / n
        std = math.sqrt(max(agg["sumsq"] / n - mean * mean, 0.0))
        img = meta["collect"]["image"]
        rel = os.path.relpath(out, args.data_root)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": 2 * n, "value_count": n,
            "shape": [lay["height"], lay["width"]], "axes": ["tiff_row", "tiff_column"],
            "collect": src["name"], "satellite": src["satellite"], "software_version": src["software_version"],
            "source_url": src["url"], "source_bytes": src["size"], "source_etag": src["etag"],
            "scale_factor": img.get("scale_factor"),
            "min": agg["min"], "max": agg["max"], "mean": round(mean, 6), "std": round(std, 4),
            "i_zero_fraction": round(zf, 6), "iq_zero_fraction": round(agg["iq_zero"] / n, 6),
            "sha256": h.hexdigest(),
        }
        rows.append(row)
        metas.append({
            "collect": src["name"], "software_version": meta.get("software_version"),
            "platform": meta["collect"].get("platform"), "start": meta["collect"].get("start_timestamp"),
            "rows": img.get("rows"), "columns": img.get("columns"), "scale_factor": img.get("scale_factor"),
            "pixel_spacing_row_m": img.get("pixel_spacing_row"), "pixel_spacing_column_m": img.get("pixel_spacing_column"),
            "radiometry": img.get("radiometry"), "algorithm": img.get("algorithm"),
            "incidence_angle_deg": img.get("center_pixel", {}).get("incidence_angle"),
            "orbit_direction": meta["collect"].get("state", {}).get("direction"),
        })
        print(f"sample {src['ordinal']} {src['name']} {lay['height']}x{lay['width']} values={n} "
              f"I=[{agg['min']},{agg['max']}] std={std:.2f} i_zero={zf:.4f} iq_zero={agg['iq_zero'] / n:.4f}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(flt_dir, "image_metadata.jsonl"), "w", encoding="utf-8") as fh:
        for m in metas:
            fh.write(json.dumps(m, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    summary = {"samples": len(rows), "values": sum(r["value_count"] for r in rows), "bytes": total}
    with open(os.path.join(flt_dir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1)
    print("build_summary", json.dumps(summary))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--sources", required=True); v.add_argument("--download-dir", required=True)
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True); b.add_argument("--download-dir", required=True)
    b.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
