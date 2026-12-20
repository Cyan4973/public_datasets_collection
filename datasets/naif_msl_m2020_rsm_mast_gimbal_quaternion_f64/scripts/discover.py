#!/usr/bin/env python3
"""Metadata-only discovery that produced sources.tsv and segments.tsv.

Run through discover.sh, which fetches the two directory listings with curl.
This script then uses curl (subprocess, respecting ~/.curlrc) for small
byte-range reads of each selected kernel (DAF file record, summary records,
segment trailers) and for the detached PDS labels. Whole kernels are never
fetched here.

Selection rule (documented in README.md):

1. MSL: names ^msl_surf_rsm_tlmenc_SSSS_EEEE_vN.bc$ in the MSLSP_1000
   data/ck listing; M2020: ^m2020_surf_rsm_tlmenc_SSSS_EEEE_vN.bc$ in the
   mars2020_spice spice_kernels/ck listing. (rover_tlm / tlmres kernels never
   match.)
2. Per (rover, sol range) keep the highest version.
3. Walk each kernel's DAF summary chain; every segment must be type 3,
   angular-velocity flag 1, and belong to the rover's azimuth or elevation
   (instrument, frame) pair.
4. Keep the whole population (no kernel is dropped). A kernel is flagged
   sparse_snapshot=1 when, for either gimbal, the summed NINTS / summed N
   exceeds 0.5: most records are then isolated single-point interpolation
   intervals (snapshot pointing rather than continuous encoder tracks).
   This flags exactly the seven M2020 kernels from sol 1139 on; the flag is
   reported, not used to filter.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ck_rsm as ck  # noqa: E402

BASES = {
    "msl": "https://naif.jpl.nasa.gov/pub/naif/pds/data/msl-m-spice-6-v1.0/mslsp_1000/data/ck",
    "m2020": "https://naif.jpl.nasa.gov/pub/naif/pds/pds4/mars2020/mars2020_spice/spice_kernels/ck",
}
LABEL_EXT = {"msl": ".lbl", "m2020": ".xml"}
NAME_RE = {
    "msl": re.compile(r"^msl_surf_rsm_tlmenc_(\d{4})_(\d{4})_v(\d+)\.bc$"),
    "m2020": re.compile(r"^m2020_surf_rsm_tlmenc_(\d{4})_(\d{4})_v(\d+)\.bc$"),
}
MAX_NINTS_FRACTION = 0.5
SOURCE_COLUMNS = [
    "rover", "file_name", "sol_start", "sol_end", "version", "size_bytes", "md5", "sha256",
    "binary_format", "fward", "bward", "segment_count",
    "azimuth_n", "azimuth_nints", "elevation_n", "elevation_nints", "label_name", "label_sha256", "max_nints_fraction", "sparse_snapshot",
]
SEGMENT_COLUMNS = [
    "file_name", "ordinal", "instrument", "frame", "data_type", "av_flag",
    "start_word", "end_word", "sclk_begin", "sclk_end", "n", "nints",
]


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
    for name in set(re.findall(r'href="([^"/]+\.bc)"', listing)):
        m = NAME_RE[rover].match(name)
        if not m:
            continue
        key = (int(m.group(1)), int(m.group(2)))
        version = int(m.group(3))
        if key not in best or version > best[key][0]:
            best[key] = (version, name)
    return [(best[k][1], k[0], k[1], best[k][0]) for k in sorted(best)]


def probe_kernel(rover: str, name: str) -> tuple[dict, list[dict], int]:
    url = f"{BASES[rover]}/{name}"
    record, size = ranged(url, 0, 1023)
    header = ck.parse_file_record(record)
    summaries = []
    number, previous = header["fward"], 0
    while number:
        rec, _ = ranged(url, (number - 1) * 1024, number * 1024 - 1)
        parsed = ck.parse_summary_record(rec, header["endian"], number)
        if parsed["prev"] != previous:
            raise SystemExit(f"{name}: broken PREV pointer")
        summaries.extend(parsed["summaries"])
        previous, number = number, parsed["next"]
    if previous != header["bward"]:
        raise SystemExit(f"{name}: summary chain does not end at BWARD")
    ck.check_known_pairs(summaries, rover)
    for s in summaries:
        if s["av_flag"] != 1 or s["end_word"] * 8 > size:
            raise SystemExit(f"{name}: bad descriptor {s}")
        trailer, _ = ranged(url, (s["end_word"] - 2) * 8, s["end_word"] * 8 - 1)
        nints, n = struct.unpack(header["endian"] + "2d", trailer)
        s["n"], s["nints"] = int(n), int(nints)
        if ck.type3_expected_length(s["n"], s["nints"]) != s["end_word"] - s["start_word"] + 1:
            raise SystemExit(f"{name}: trailer inconsistent with segment length")
    return header, summaries, size


def label_facts(rover: str, name: str, size: int) -> tuple[str, str, str]:
    label_name = name[:-3] + LABEL_EXT[rover]
    body, _ = curl(f"{BASES[rover]}/{label_name}")
    text = body.decode("utf-8", errors="replace")
    md5 = "-"
    if rover == "msl":
        for needle in ('DATA_SET_ID                  = "MSL-M-SPICE-6-V1.0"', f'PRODUCT_ID                   = "{name}"', "KERNEL_TYPE_ID               = CK"):
            if needle not in text:
                raise SystemExit(f"{label_name}: missing {needle!r}")
    else:
        if f"<file_name>{name}</file_name>" not in text or "<kernel_type>CK</kernel_type>" not in text:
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
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    listings = {"msl": args.msl_listing.read_text(errors="replace"), "m2020": args.m2020_listing.read_text(errors="replace")}
    sources, segments = [], []
    for rover in ("msl", "m2020"):
        for name, sol0, sol1, version in select(listings[rover], rover):
            header, summaries, size = probe_kernel(rover, name)
            totals = {}
            for gimbal in ("azimuth", "elevation"):
                chosen = ck.gimbal_segments(summaries, rover, gimbal)
                if not chosen:
                    raise SystemExit(f"{name}: no {gimbal} segments")
                totals[gimbal] = (sum(s["n"] for _, s in chosen), sum(s["nints"] for _, s in chosen))
            fractions = {g: nints / n for g, (n, nints) in totals.items()}
            sparse = int(max(fractions.values()) > MAX_NINTS_FRACTION)
            label_name, label_sha, md5 = label_facts(rover, name, size)
            sources.append({
                "rover": rover, "file_name": name, "sol_start": f"{sol0:04d}", "sol_end": f"{sol1:04d}", "version": version,
                "size_bytes": size, "md5": md5, "sha256": "-", "binary_format": header["binary_format"],
                "fward": header["fward"], "bward": header["bward"], "segment_count": len(summaries),
                "azimuth_n": totals["azimuth"][0], "azimuth_nints": totals["azimuth"][1],
                "elevation_n": totals["elevation"][0], "elevation_nints": totals["elevation"][1],
                "label_name": label_name, "label_sha256": label_sha,
                "max_nints_fraction": f"{max(fractions.values()):.4f}", "sparse_snapshot": sparse,
            })
            for ordinal, s in enumerate(summaries):
                segments.append({
                    "file_name": name, "ordinal": ordinal, "instrument": s["instrument"], "frame": s["frame"],
                    "data_type": s["data_type"], "av_flag": s["av_flag"], "start_word": s["start_word"],
                    "end_word": s["end_word"], "sclk_begin": repr(s["sclk_begin"]), "sclk_end": repr(s["sclk_end"]),
                    "n": s["n"], "nints": s["nints"],
                })
            print(f"{rover} {name} size={size} {header['binary_format']} segments={len(summaries)} totals={totals}", flush=True)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    with (args.out_dir / "sources.tsv").open("w", encoding="utf-8") as handle:
        handle.write("\t".join(SOURCE_COLUMNS) + "\n")
        for row in sources:
            handle.write("\t".join(str(row[c]) for c in SOURCE_COLUMNS) + "\n")
    with (args.out_dir / "segments.tsv").open("w", encoding="utf-8") as handle:
        handle.write("\t".join(SEGMENT_COLUMNS) + "\n")
        for row in segments:
            handle.write("\t".join(str(row[c]) for c in SEGMENT_COLUMNS) + "\n")
    flagged = sum(r["sparse_snapshot"] for r in sources)
    print(f"selected {len(sources)} kernels ({sum(r['size_bytes'] for r in sources)} bytes), {len(segments)} segments; sparse_snapshot flagged {flagged}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
