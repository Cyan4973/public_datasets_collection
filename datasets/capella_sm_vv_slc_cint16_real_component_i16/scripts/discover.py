#!/usr/bin/env python3
"""Discovery helper for capella_sm_vv_slc_cint16_real_component_i16.

list   : parse S3 ListObjectsV2 pages, print SM VV SLC .tif keys (key, lastmod, etag, size)
select : parse the probed IFD regions, write discovery_probes.tsv and sources.tsv

Selection policy (deterministic):
  * key name CAPELLA_Cnn_SM_SLC_VV_<start>_<stop>.tif
  * IFD layout: single IFD, CInt16 (BitsPerSample 32, SampleFormat 5), Deflate
    (8), Predictor absent/1, chunky, 512x512 tiles, IFD at the file tail
  * Capella JSON: product_type SLC, collect.mode stripmap, V/V polarisation,
    image.data_type CInt16, image.rows/columns == TIFF height/width,
    software_version 2.61.x .. 2.64.x (the tail-IFD processor generation)
  * order eligible files by I-plane bytes (width*height*2) ascending (key as
    tie-break) and take them while the cumulative I-plane bytes stay <= BUDGET
    (smallest whole collects first, to maximise the number of whole images
    under the 1 GB primary cap; no image is cropped or tiled).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capella_slc  # noqa: E402

NAME_RE = re.compile(r"^CAPELLA_(C\d\d)_SM_SLC_VV_(\d{14})_(\d{14})$")
ALLOWED_SW = re.compile(r"^2\.6[1-4]\.\d+$")
BUDGET = 985_000_000
MAX_FILES = 40


def cmd_list(args):
    rows = []
    pages = sorted(glob.glob(os.path.join(args.list_dir, "page_*.xml")), key=lambda p: int(re.findall(r"\d+", os.path.basename(p))[0]))
    for p in pages:
        t = open(p, encoding="utf-8").read()
        for m in re.finditer(r"<Contents><Key>([^<]*)</Key><LastModified>([^<]*)</LastModified><ETag>([^<]*)</ETag><Size>(\d+)</Size>", t):
            key = m.group(1)
            name = os.path.basename(key)[:-4] if key.endswith(".tif") else ""
            if name and NAME_RE.match(name) and key == f"data/{_date_path(key)}/{name}/{name}.tif":
                rows.append((key, m.group(2), m.group(3).replace("&quot;", "").replace('"', ""), m.group(4)))
    for r in rows:
        print("\t".join(r))


def _date_path(key):
    parts = key.split("/")
    return "/".join(parts[1:4])


def probe_reader(probe_dir, name):
    hdr = open(os.path.join(probe_dir, name + ".hdr"), "rb").read()
    buf = open(os.path.join(probe_dir, name + ".ifd"), "rb").read()
    base = int(open(os.path.join(probe_dir, name + ".base")).read().strip())

    def read_at(off, n):
        if off + n <= 8:
            return hdr[off:off + n]
        o = off - base
        if o < 0 or o + n > len(buf):
            raise capella_slc.LayoutError(f"probe window does not cover {off}+{n}")
        return buf[o:o + n]
    return read_at


def cmd_select(args):
    cands = [l.rstrip("\n").split("\t") for l in open(args.candidates, encoding="utf-8") if l.strip()]
    probes = []
    for key, lastmod, etag, size in cands:
        name = os.path.basename(key)[:-4]
        sat, start, _stop = NAME_RE.match(name).groups()
        rec = {"name": name, "satellite": sat, "start": start, "size": int(size), "etag": etag,
               "last_modified": lastmod, "key": key, "ifd_offset": "", "width": "", "height": "",
               "software_version": "", "scale_factor": "", "primary_bytes": "", "status": "", "reason": ""}
        try:
            ifd = capella_slc.parse_ifd(probe_reader(args.probe_dir, name))
            lay = capella_slc.layout(ifd)
        except (OSError, capella_slc.LayoutError, ValueError) as exc:
            rec["status"], rec["reason"] = "excluded", f"layout: {exc}"
            probes.append(rec)
            continue
        meta = lay["meta"]
        img = meta.get("collect", {}).get("image", {})
        radar = meta.get("collect", {}).get("radar", {})
        rec.update(ifd_offset=lay["ifd_offset"], width=lay["width"], height=lay["height"],
                   software_version=meta.get("software_version", ""), scale_factor=img.get("scale_factor", ""),
                   primary_bytes=lay["width"] * lay["height"] * 2)
        reasons = []
        if (lay["tile_w"], lay["tile_h"]) != (512, 512):
            reasons.append(f"tile {lay['tile_w']}x{lay['tile_h']}")
        if lay["ifd_offset"] == 8:
            reasons.append("IFD at file head (pre-2.61 product layout)")
        if meta.get("product_type") != "SLC":
            reasons.append(f"product_type {meta.get('product_type')}")
        if meta.get("collect", {}).get("mode") != "stripmap":
            reasons.append(f"mode {meta.get('collect', {}).get('mode')}")
        if (radar.get("transmit_polarization"), radar.get("receive_polarization")) != ("V", "V"):
            reasons.append("polarisation not VV")
        if img.get("data_type") != "CInt16":
            reasons.append(f"data_type {img.get('data_type')}")
        if (img.get("rows"), img.get("columns")) != (lay["height"], lay["width"]):
            reasons.append("JSON rows/columns != TIFF size")
        if not ALLOWED_SW.match(str(rec["software_version"])):
            reasons.append(f"software_version {rec['software_version']} outside 2.61-2.64")
        rec["status"] = "excluded" if reasons else "eligible"
        rec["reason"] = "; ".join(reasons)
        probes.append(rec)

    eligible = sorted((r for r in probes if r["status"] == "eligible"), key=lambda r: (r["primary_bytes"], r["key"]))
    total = 0
    chosen = []
    for r in eligible:
        if len(chosen) >= MAX_FILES or total + r["primary_bytes"] > BUDGET:
            r["status"], r["reason"] = "eligible_not_selected", "beyond I-plane-size-ordered primary budget"
            continue
        total += r["primary_bytes"]
        r["status"] = "selected"
        chosen.append(r)

    cols = ["name", "satellite", "start", "size", "etag", "last_modified", "ifd_offset", "width", "height",
            "software_version", "scale_factor", "primary_bytes", "status", "reason", "key"]
    with open(args.probes_out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in sorted(probes, key=lambda r: r["name"]):
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    scol = ["ordinal", "name", "satellite", "size", "etag", "ifd_offset", "width", "height",
            "software_version", "scale_factor", "primary_bytes", "url"]
    with open(args.sources_out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(scol) + "\n")
        for i, r in enumerate(sorted(chosen, key=lambda r: r["name"]), 1):
            r = dict(r, ordinal=f"{i:02d}", url=f"https://capella-open-data.s3.amazonaws.com/{r['key']}")
            fh.write("\t".join(str(r[c]) for c in scol) + "\n")
    stat = {}
    for r in probes:
        stat[r["status"]] = stat.get(r["status"], 0) + 1
    print(json.dumps({"candidates": len(probes), "status": stat, "selected": len(chosen),
                      "selected_download_bytes": sum(r["size"] for r in chosen), "selected_primary_bytes": total}))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("list"); a.add_argument("--list-dir", required=True)
    b = sub.add_parser("select")
    b.add_argument("--candidates", required=True); b.add_argument("--probe-dir", required=True)
    b.add_argument("--probes-out", required=True); b.add_argument("--sources-out", required=True)
    args = ap.parse_args()
    {"list": cmd_list, "select": cmd_select}[args.cmd](args)


if __name__ == "__main__":
    main()
