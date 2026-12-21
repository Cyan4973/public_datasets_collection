#!/usr/bin/env python3
"""Metadata-only discovery that produced sources.tsv.

Run through discover.sh, which fetches the two directory listings with curl.
This script then uses curl (subprocess, respecting ~/.curlrc) for small
byte-range reads of each selected kernel (DAF file record, summary records,
rover segment trailer) and for the detached PDS labels. Whole kernels are
never fetched here.

Selection rule (documented in README.md):

1. MSL: names ^msl_surf_rover_loc_SSSS_EEEE_vN.bsp$ in the MSLSP_1000
   data/spk listing; M2020: ^m2020_surf_rover_loc_SSSS_EEEE_vN.bsp$ in the
   mars2020_spice spice_kernels/spk listing.
2. Per (rover, sol range) keep the highest version (all are v1 as of
   2026-12-20).
3. Walk each kernel's DAF summary chain; every segment describing the rover
   body (target -76 / -168) must be centre 499, frame 10014 (IAU_MARS),
   type 9, and the rover segments must abut in time (one per kernel except
   the SPKMERGE kernel msl_surf_rover_loc_0000_2003, which has five); each
   length must match 6N + N + floor((N-1)/100) + 2.
"""
from __future__ import annotations

import argparse
import re
import struct
import subprocess
import sys
import hashlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_rover as spk  # noqa: E402

BASES = {
    "msl": "https://naif.jpl.nasa.gov/pub/naif/pds/data/msl-m-spice-6-v1.0/mslsp_1000/data/spk",
    "m2020": "https://naif.jpl.nasa.gov/pub/naif/pds/pds4/mars2020/mars2020_spice/spice_kernels/spk",
}
LABEL_EXT = {"msl": ".lbl", "m2020": ".xml"}
NAME_RE = {
    "msl": re.compile(r"^msl_surf_rover_loc_(\d{4})_(\d{4})_v(\d+)\.bsp$"),
    "m2020": re.compile(r"^m2020_surf_rover_loc_(\d{4})_(\d{4})_v(\d+)\.bsp$"),
}
COLUMNS = [
    "rover", "file_name", "sol_start", "sol_end", "version", "size_bytes", "md5", "sha256",
    "binary_format", "fward", "bward", "segment_count", "rover_segment_count", "n_total",
    "label_name", "label_sha256",
]
SEGMENT_COLUMNS = ["file_name", "ordinal", "start_word", "end_word", "n", "degree", "et_begin", "et_end"]


def curl(url: str, byte_range: str | None = None) -> tuple[bytes, str]:
    cmd = ["curl", "-sS", "-f", "-L", "--max-time", "120", "--retry", "3", "-D", "-", "-o", "-"]
    if byte_range:
        cmd += ["-r", byte_range]
    blob = subprocess.run(cmd + [url], capture_output=True, check=True).stdout
    pos = 0
    head = ""
    while blob[pos:].startswith(b"HTTP/"):
        end = blob.find(b"\r\n\r\n", pos)
        head = blob[pos:end].decode("latin-1")
        pos = end + 4
    return blob[pos:], head


def ranged(url: str, first: int, last: int) -> tuple[bytes, int]:
    body, head = curl(url, f"{first}-{last}")
    match = re.search(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)", head)
    if not match or int(match.group(1)) != first or len(body) != last - first + 1:
        raise SystemExit(f"bad range response from {url} for {first}-{last}")
    return body, int(match.group(3))


def select(listing: str, rover: str) -> list[tuple[str, int, int, int]]:
    best: dict[tuple[int, int], tuple[int, str]] = {}
    for name in set(re.findall(r'href="([^"/]+\.bsp)"', listing)):
        m = NAME_RE[rover].match(name)
        if not m:
            continue
        key = (int(m.group(1)), int(m.group(2)))
        version = int(m.group(3))
        if key not in best or version > best[key][0]:
            best[key] = (version, name)
    return [(best[k][1], k[0], k[1], best[k][0]) for k in sorted(best)]


def probe_kernel(rover: str, name: str) -> dict:
    url = f"{BASES[rover]}/{name}"
    record, size = ranged(url, 0, 1023)
    header = spk.parse_file_record(record)

    def rec(n: int) -> bytes:
        return ranged(url, (n - 1) * 1024, n * 1024 - 1)[0]

    summaries = spk.walk_summaries(rec, header, size // 1024)
    segs = spk.select_rover_segments(summaries, rover)
    seg_rows = []
    for ordinal, seg in enumerate(segs):
        trailer, _ = ranged(url, (seg["end_word"] - 2) * 8, seg["end_word"] * 8 - 1)
        degree, n = struct.unpack(header["endian"] + "2d", trailer)
        n = int(n)
        if spk.type9_expected_length(n) != seg["end_word"] - seg["start_word"] + 1:
            raise SystemExit(f"{name}: trailer N={n} inconsistent with segment length")
        seg_rows.append({
            "file_name": name, "ordinal": str(ordinal), "start_word": str(seg["start_word"]),
            "end_word": str(seg["end_word"]), "n": str(n), "degree": str(int(degree)),
            "et_begin": repr(seg["et_begin"]), "et_end": repr(seg["et_end"]),
        })
    return seg_rows, {
        "size_bytes": size,
        "binary_format": header["binary_format"],
        "fward": header["fward"],
        "bward": header["bward"],
        "segment_count": len(summaries),
        "rover_segment_count": len(segs),
        "n_total": sum(int(r["n"]) for r in seg_rows),
    }


def label_facts(rover: str, name: str, size: int) -> tuple[str, str, str]:
    label_name = name[: -len(".bsp")] + LABEL_EXT[rover]
    body, _ = curl(f"{BASES[rover]}/{label_name}")
    text = body.decode("utf-8", errors="replace")
    md5 = "-"
    if rover == "msl":
        for needle in ('"MSL-M-SPICE-6-V1.0"', f'"{name}"', "KERNEL_TYPE_ID", "SPK"):
            if needle not in text:
                raise SystemExit(f"{label_name}: missing {needle!r}")
    else:
        if f"<file_name>{name}</file_name>" not in text or "<kernel_type>SPK</kernel_type>" not in text:
            raise SystemExit(f"{label_name}: file_name/kernel_type mismatch")
        m = re.search(r'<file_size unit="byte">(\d+)</file_size>', text)
        if not m or int(m.group(1)) != size:
            raise SystemExit(f"{label_name}: label file_size disagrees with server size {size}")
        md5 = re.search(r"<md5_checksum>([0-9a-f]{32})</md5_checksum>", text).group(1)
    return label_name, hashlib.sha256(body).hexdigest(), md5


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--msl-listing", required=True, type=Path)
    parser.add_argument("--m2020-listing", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--segments-out", required=True, type=Path)
    args = parser.parse_args()
    listings = {"msl": args.msl_listing.read_text(errors="replace"), "m2020": args.m2020_listing.read_text(errors="replace")}
    rows, segment_rows = [], []
    for rover in ("msl", "m2020"):
        picked = select(listings[rover], rover)
        print(f"{rover}: {len(picked)} kernels", file=sys.stderr)
        for name, s0, s1, version in picked:
            seg_rows, facts = probe_kernel(rover, name)
            segment_rows.extend(seg_rows)
            label_name, label_sha, md5 = label_facts(rover, name, facts["size_bytes"])
            row = {
                "rover": rover, "file_name": name, "sol_start": f"{s0:04d}", "sol_end": f"{s1:04d}",
                "version": str(version), "md5": md5, "sha256": "-", "label_name": label_name,
                "label_sha256": label_sha,
            }
            row.update({k: str(v) for k, v in facts.items()})
            rows.append(row)
            print(f"  {name} size={facts['size_bytes']} segs={facts['segment_count']} rover_segs={facts['rover_segment_count']} N={facts['n_total']}", file=sys.stderr)
    with args.out.open("w") as fh:
        fh.write("\t".join(COLUMNS) + "\n")
        for row in rows:
            fh.write("\t".join(row[c] for c in COLUMNS) + "\n")
    with args.segments_out.open("w") as fh:
        fh.write("\t".join(SEGMENT_COLUMNS) + "\n")
        for row in segment_rows:
            fh.write("\t".join(row[c] for c in SEGMENT_COLUMNS) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
