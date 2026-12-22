#!/usr/bin/env python3
"""Download-side validation helper (no network I/O; download.sh fetches with curl).

Commands
  cdcheck TAIL ZIP_KEY ZIP_SIZE SOURCES
      Parse the zip's EOCD/central directory from the fetched tail and require
      that the set of ``*_binned2.hdf5`` members equals the rows of SOURCES for
      this zip, with identical offsets, sizes and CRC-32 values.
  probe PART SCAN_ID SOURCES
      Inflate the member prefix and decide whether it already contains the
      dataset header, the B-tree leaf chain up to chunk-row nav_y=32 and all 64
      target chunks.  Prints ``ok`` or ``need <member_range_bytes>``.  Exits
      non-zero on any semantic error (wrong member, wrong shape/dtype/chunks,
      bad filters, undecodable chunk).
  finalize PART SIDECAR SCAN_ID SOURCES URL
      Re-run the probe, fully decode the 64 target chunks, check the count
      range, and write a JSON sidecar (prefix length + sha256, chunk table).
  check PREFIX SIDECAR SCAN_ID SOURCES
      Validate an existing prefix against its sidecar (and the pinned
      prefix_bytes/prefix_sha256 columns when set).
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import l4d  # noqa: E402


def load_sources(path: str) -> list[dict]:
    lines = open(path, encoding="utf-8").read().splitlines()
    hdr = lines[0].split("\t")
    return [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:] if ln]


def row_for(sources: str, scan_id: str) -> dict:
    rows = [r for r in load_sources(sources) if r["scan_id"] == scan_id]
    if len(rows) != 1:
        raise SystemExit(f"scan {scan_id} not unique in sources.tsv")
    return rows[0]


def member_args(r: dict) -> tuple[str, int, int, int]:
    return r["member_name"], int(r["crc32"], 16), int(r["compressed_size"]), int(r["uncompressed_size"])


def member_range_bytes(zprefix: bytes, r: dict) -> int:
    name, crc, cs, us = member_args(r)
    start = l4d.parse_local_header(zprefix, name, crc, cs, us)
    return start + cs


def analyse(zprefix: bytes, r: dict) -> tuple[dict, dict, l4d.Prefix]:
    name, crc, cs, us = member_args(r)
    h = l4d.inflate_prefix(zprefix, name, crc, cs, us)
    f = l4d.Prefix(h, us)
    info = l4d.dataset_info(f)
    chunks = l4d.target_chunks_by_chain(f)
    return info, chunks, f


def cmd_cdcheck(tail_path: str, zip_key: str, zip_size: str, sources: str) -> None:
    zsize = int(zip_size)
    tail = open(tail_path, "rb").read()
    tail_start = zsize - len(tail)
    cd_off, cd_size, n = l4d.parse_eocd(tail, tail_start, zsize)
    if cd_off < tail_start:
        raise SystemExit("central directory starts before the fetched tail")
    ents = l4d.parse_central_directory(tail[cd_off - tail_start:cd_off - tail_start + cd_size], n)
    members = {e["name"]: e for e in ents if e["name"].endswith("_binned2.hdf5")}
    rows = [r for r in load_sources(sources) if r["zip_key"] == zip_key]
    if not rows:
        raise SystemExit(f"no sources rows for {zip_key}")
    if {r["member_name"] for r in rows} != set(members):
        raise SystemExit(f"{zip_key}: binned2 members {sorted(members)} != sources rows")
    for r in rows:
        e = members[r["member_name"]]
        got = (cd_off, cd_size, e["method"], e["local_header_offset"], e["compressed_size"],
               e["uncompressed_size"], f"{e['crc32']:08x}")
        want = (int(r["cd_offset"]), int(r["cd_size"]), 8, int(r["local_header_offset"]),
                int(r["compressed_size"]), int(r["uncompressed_size"]), r["crc32"])
        if got != want:
            raise SystemExit(f"{r['scan_id']}: central directory {got} != pinned {want}")
    print(f"cd ok {zip_key} entries={n} binned2_members={len(members)}")


def cmd_probe(part: str, scan_id: str, sources: str) -> None:
    r = row_for(sources, scan_id)
    z = open(part, "rb").read()
    full = member_range_bytes(z, r)
    if len(z) > full:
        raise SystemExit("prefix longer than the member range")
    try:
        info, chunks, f = analyse(z, r)
        for x in l4d.TARGET_X_OFFSETS:
            addr, size, mask = chunks[x]
            l4d.decode_chunk(f.read(addr, size), mask, info["filters"])
    except l4d.PrefixShort as exc:
        print(f"need {full}")
        print(f"  ({exc})", file=sys.stderr)
        return
    print("ok")


def cmd_finalize(part: str, sidecar: str, scan_id: str, sources: str, url: str) -> None:
    r = row_for(sources, scan_id)
    z = open(part, "rb").read()
    info, chunks, f = analyse(z, r)
    row = l4d.assemble_row(f, chunks, info["filters"])
    hist0 = row.count(0)
    top = max(row)
    if top > l4d.MAX_COUNT:
        raise SystemExit(f"{scan_id}: count {top} exceeds the 2x2-binned 6-bit ceiling {l4d.MAX_COUNT}")
    if hist0 == len(row) or hist0 / len(row) > 0.999:
        raise SystemExit(f"{scan_id}: target raster lines are (nearly) empty")
    meta = {
        "scan_id": scan_id,
        "zip_url": url,
        "member_name": r["member_name"],
        "range_start": int(r["local_header_offset"]),
        "prefix_bytes": len(z),
        "prefix_sha256": l4d.sha256_file(part),
        "inflated_bytes": len(f.buf),
        "member_uncompressed_size": int(r["uncompressed_size"]),
        "dataset_object_header": info["dataset_object_header"],
        "btree_root": info["btree_root"],
        "filters": info["filters"],
        "target_nav_y": l4d.TARGET_NAV_Y,
        "chunks": {str(x): list(chunks[x]) for x in l4d.TARGET_X_OFFSETS},
        "max_count": top,
        "zero_fraction": round(hist0 / len(row), 6),
    }
    tmp = sidecar + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1, sort_keys=True)
    os.replace(tmp, sidecar)
    print(f"finalized {scan_id} prefix_bytes={len(z)} inflated={len(f.buf)} zero_fraction={meta['zero_fraction']} max={top}")


def cmd_check(prefix: str, sidecar: str, scan_id: str, sources: str) -> None:
    r = row_for(sources, scan_id)
    meta = json.load(open(sidecar, encoding="utf-8"))
    size = os.path.getsize(prefix)
    if meta.get("scan_id") != scan_id or meta.get("prefix_bytes") != size:
        raise SystemExit(1)
    if r["prefix_bytes"] != "-" and int(r["prefix_bytes"]) != size:
        raise SystemExit(1)
    digest = l4d.sha256_file(prefix)
    if digest != meta.get("prefix_sha256"):
        raise SystemExit(1)
    if r["prefix_sha256"] != "-" and digest != r["prefix_sha256"]:
        raise SystemExit(1)
    with open(prefix, "rb") as fh:
        head = fh.read(4096)
    name, crc, cs, us = member_args(r)
    l4d.parse_local_header(head, name, crc, cs, us)


def main(argv: list[str]) -> None:
    cmd, args = argv[1], argv[2:]
    {"cdcheck": cmd_cdcheck, "probe": cmd_probe, "finalize": cmd_finalize, "check": cmd_check}[cmd](*args)


if __name__ == "__main__":
    main(sys.argv)
