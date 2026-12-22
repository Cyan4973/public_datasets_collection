#!/usr/bin/env python3
"""Rebuild scripts/assets.tsv from discover.sh fetches (documentation of how the pin was made).

Inputs (under --work):
  api_page_<offset>.json   ambientCG v2 full_json pages (type=Material, sort=Alphabet,
                           include=mapData,downloadData)
  tails/<asset>.tail       last 8192 bytes of <asset>_2K-PNG.zip (central directory)
  heads/<asset>.head       first 1024 bytes at the AmbientOcclusion member's local header
Modes:
  assets  print "<asset> <zip_size>" for every eligible asset (PBRProcedural, an
          'ambient-occlusion' map, a 2K-PNG zip)
  heads   print "<asset> <start> <end>" for the 1 KiB local-header probe of each AO member
  table   emit assets.tsv on stdout
"""
from __future__ import annotations

import argparse
import glob
import json
import struct
from pathlib import Path

STRIDE = 8
TAIL_BYTES = 8192
HEAD_BYTES = 1024


def eligible_assets(work: Path) -> dict[str, dict]:
    assets: dict[str, dict] = {}
    total = None
    seen = 0
    for page in sorted(glob.glob(str(work / "api_page_*.json"))):
        doc = json.loads(Path(page).read_text(encoding="utf-8"))
        total = doc["numberOfResults"]
        seen += len(doc["foundAssets"])
        for asset in doc["foundAssets"]:
            # creationMethod is the reliable field; creationMethodName is mislabelled in the API.
            if asset["creationMethod"] != "PBRProcedural":
                continue
            if "ambient-occlusion" not in (asset.get("maps") or []):
                continue
            if zip_2k_png(asset) is None:
                continue
            assets[asset["assetId"]] = asset
    if total is None or seen != total:
        raise SystemExit(f"API paging incomplete: saw {seen} of {total}")
    return dict(sorted(assets.items()))


def zip_2k_png(asset: dict) -> dict | None:
    cats = asset["downloadFolders"]["default"]["downloadFiletypeCategories"]
    if not isinstance(cats, dict) or "zip" not in cats:
        return None  # e.g. Ground095C/Ground096C list no downloads at all
    hits = [d for d in cats["zip"]["downloads"] if d["attribute"] == "2K-PNG"]
    if len(hits) > 1:
        raise SystemExit(f"{asset['assetId']}: several 2K-PNG zips")
    return hits[0] if hits else None


def ao_entry(asset_id: str, zip_size: int, tail: bytes) -> dict:
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise SystemExit(f"{asset_id}: no EOCD in tail")
    _sig, _d, _cd, _n1, count, _cdsize, cdoff, _cl = struct.unpack_from("<IHHHHIIH", tail, eocd)
    pos = cdoff - (zip_size - len(tail))
    if pos < 0:
        raise SystemExit(f"{asset_id}: central directory not inside tail")
    wanted = f"{asset_id}_2K-PNG_AmbientOcclusion.png"
    found = None
    for _ in range(count):
        fields = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, pos)
        if fields[0] != 0x02014B50:
            raise SystemExit(f"{asset_id}: bad central directory entry")
        name_len, extra_len, comment_len = fields[10], fields[11], fields[12]
        name = tail[pos + 46:pos + 46 + name_len].decode()
        if name == wanted:
            found = {"method": fields[4], "flags": fields[3], "crc": fields[7],
                     "csize": fields[8], "usize": fields[9], "lho": fields[16]}
        pos += 46 + name_len + extra_len + comment_len
    if not found:
        raise SystemExit(f"{asset_id}: no {wanted} member")
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["assets", "heads", "table"])
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    assets = eligible_assets(args.work)
    if args.mode == "assets":
        for asset_id, asset in assets.items():
            print(asset_id, zip_2k_png(asset)["size"])
        return
    rows = []
    for index, (asset_id, asset) in enumerate(assets.items()):
        zip_size = int(zip_2k_png(asset)["size"])
        entry = ao_entry(asset_id, zip_size, (args.work / "tails" / f"{asset_id}.tail").read_bytes())
        if args.mode == "heads":
            print(asset_id, entry["lho"], min(entry["lho"] + HEAD_BYTES, zip_size) - 1)
            continue
        status = "ok"
        if entry["method"] != 0 or entry["flags"] & 0x0009 or entry["csize"] != entry["usize"]:
            status = f"not_stored_m{entry['method']}_f{entry['flags']}"
        head = (args.work / "heads" / f"{asset_id}.head").read_bytes()
        sig, _v, _f, method, _t, _d, crc, csize, _u, name_len, extra_len = struct.unpack_from(
            "<IHHHHHIIIHH", head, 0)
        if sig != 0x04034B50 or method != entry["method"] or crc != entry["crc"] or csize != entry["csize"]:
            raise SystemExit(f"{asset_id}: local header disagrees with central directory")
        data_off = 30 + name_len + extra_len
        png = head[data_off:data_off + 33]
        width = height = depth = color = interlace = -1
        if status == "ok":
            if png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
                status = "not_png"
            else:
                width, height, depth, color, _c, _fl, interlace = struct.unpack(">IIBBBBB", png[16:29])
                if (width, height) != (2048, 2048):
                    status = f"geometry_{width}x{height}"
                elif depth != 8 or color != 0:
                    status = f"ihdr_depth{depth}_colour{color}"
                elif interlace != 0:
                    status = "interlaced"
        rows.append([asset_id, index // STRIDE, index % STRIDE, asset["releaseDate"][:10],
                     asset["displayCategory"], zip_size, entry["lho"], entry["lho"] + data_off,
                     entry["csize"], f"{entry['crc']:08x}", width, height, depth, color, status])
    if args.mode == "heads":
        return
    print("\t".join(["asset_id", "slot", "slot_rank", "release_date", "display_category", "zip_size",
                     "member_lho", "member_data_offset", "member_size", "member_crc32",
                     "width", "height", "bit_depth", "color_type", "ihdr_status"]))
    for row in rows:
        print("\t".join(map(str, row)))


if __name__ == "__main__":
    main()
