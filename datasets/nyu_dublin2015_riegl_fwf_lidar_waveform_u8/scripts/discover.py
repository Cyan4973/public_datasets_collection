#!/usr/bin/env python3
"""Resolve the pinned member list (sources.tsv) for the Dublin 2015 FWF recipe.

Documentation of how sources.tsv was produced; download.sh does not run it.
It issues only metadata requests through curl: the InvenioRDM record and file
listing, the ZIP64 end-of-central-directory tail and central directory of every
per-tile zip, and the 30-byte local header (+ name/extra) of every selected
member, so that download.sh can range-fetch the raw deflate stream directly.

Selection rule (deterministic): in the 39 per-tile zips
(nyu_2451_*_manifest_T_x_y.zip), take every LAS 1.3 external waveform file
`*_las/T_x_y/F_<flightline>_T_x_y.wdp` whose uncompressed size is between
4,000,000 and 24,000,000 bytes inclusive, paired with the LAS point file of the
same base name (needed to validate packet descriptors and byte coverage).
The per-flight-line zips are not used: they repeat the same pulses.

Usage:  python3 discover.py OUT_TSV
"""
from __future__ import annotations

import json
import struct
import subprocess
import sys

RECORD = "aqjnq-6c976"
API = f"https://ultraviolet.library.nyu.edu/api/records/{RECORD}"
MIN_USIZE = 4_000_000
MAX_USIZE = 24_000_000


def curl(url: str, byte_range: tuple[int, int] | None = None) -> bytes:
    cmd = ["curl", "-sSfL", "--retry", "5", "--max-time", "300"]
    if byte_range:
        cmd += ["-r", f"{byte_range[0]}-{byte_range[1]}"]
    out = subprocess.run(cmd + [url], check=True, capture_output=True).stdout
    if byte_range and len(out) != byte_range[1] - byte_range[0] + 1:
        raise SystemExit(f"short range read {url} {byte_range} -> {len(out)}")
    return out


def content_url(key: str) -> str:
    return f"{API}/files/{key}/content"


def central_directory(key: str, size: int) -> list[dict]:
    url = content_url(key)
    tail_len = min(size, 65536 + 22 + 20 + 56)
    tail = curl(url, (size - tail_len, size - 1))
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        raise SystemExit(f"{key}: no EOCD")
    _, _, _, _, n, cd_size, cd_off, _ = struct.unpack_from("<IHHHHIIH", tail, i)
    if 0xFFFFFFFF in (cd_off, cd_size) or n == 0xFFFF:
        j = tail.rfind(b"PK\x06\x07")
        _, _, e64_off, _ = struct.unpack_from("<IIQI", tail, j)
        e64 = curl(url, (e64_off, e64_off + 55))
        if e64[:4] != b"PK\x06\x06":
            raise SystemExit(f"{key}: bad ZIP64 EOCD")
        n, cd_size, cd_off = struct.unpack_from("<QQQ", e64, 32)
    cd = curl(url, (cd_off, cd_off + cd_size - 1))
    members, p = [], 0
    for _ in range(n):
        if cd[p:p + 4] != b"PK\x01\x02":
            raise SystemExit(f"{key}: bad central header at {p}")
        (method, crc, csize, usize, fnl, exl, cml) = struct.unpack_from("<H4xIIIHHH", cd, p + 10)
        lho = struct.unpack_from("<I", cd, p + 42)[0]
        name = cd[p + 46:p + 46 + fnl].decode("utf-8")
        extra = cd[p + 46 + fnl:p + 46 + fnl + exl]
        q = 0
        while q + 4 <= len(extra):
            hid, hl = struct.unpack_from("<HH", extra, q)
            if hid == 1:
                r = q + 4
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack_from("<Q", extra, r)[0]; r += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack_from("<Q", extra, r)[0]; r += 8
                if lho == 0xFFFFFFFF:
                    lho = struct.unpack_from("<Q", extra, r)[0]; r += 8
            q += 4 + hl
        members.append(dict(name=name, method=method, crc=crc, csize=csize, usize=usize, lho=lho))
        p += 46 + fnl + exl + cml
    return members


def data_offset(key: str, member: dict) -> int:
    lh = curl(content_url(key), (member["lho"], member["lho"] + 29))
    if lh[:4] != b"PK\x03\x04":
        raise SystemExit(f"{key}: bad local header for {member['name']}")
    fnl, exl = struct.unpack_from("<HH", lh, 26)
    return member["lho"] + 30 + fnl + exl


def main() -> None:
    out_path = sys.argv[1]
    record = json.loads(curl(API))
    rights = [r.get("id") for r in record["metadata"].get("rights", [])]
    if rights != ["cc-by-4.0"]:
        raise SystemExit(f"unexpected rights {rights}")
    files = json.loads(curl(f"{API}/files"))["entries"]
    rows = []
    for entry in sorted(files, key=lambda e: e["key"]):
        key = entry["key"]
        if "_manifest_T_" not in key or not key.endswith(".zip"):
            continue
        members = central_directory(key, entry["size"])
        by_name = {m["name"]: m for m in members}
        for m in sorted(members, key=lambda m: m["name"]):
            if not m["name"].endswith(".wdp") or "_las/" not in m["name"]:
                continue
            if not MIN_USIZE <= m["usize"] <= MAX_USIZE:
                continue
            las = by_name[m["name"][:-4] + ".las"]
            base = m["name"].rsplit("/", 1)[1][:-4]
            flight, tile = base.split("_T_")
            for kind, mm in (("wdp", m), ("las", las)):
                if mm["method"] != 8:
                    raise SystemExit(f"{mm['name']}: method {mm['method']}")
                rows.append([base, flight, "T_" + tile, key, str(entry["size"]), entry["checksum"], kind,
                             mm["name"], str(data_offset(key, mm)), str(mm["csize"]), str(mm["usize"]),
                             f"{mm['crc']:08x}"])
        print(key, len(members), file=sys.stderr)
    header = ["sample_id", "flight_line", "tile", "zip_key", "zip_size", "zip_checksum", "kind", "member",
              "data_offset", "compressed_size", "uncompressed_size", "crc32"]
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(header) + "\n")
        for row in rows:
            fh.write("\t".join(row) + "\n")
    print(f"wrote {len(rows)} member rows", file=sys.stderr)


if __name__ == "__main__":
    main()
