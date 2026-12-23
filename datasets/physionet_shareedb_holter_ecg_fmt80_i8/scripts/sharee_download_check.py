#!/usr/bin/env python3
"""Semantic check of the downloaded SHAREE files against the pins.

Re-hashes RECORDS, SHA256SUMS.txt and every pinned .hea/.dat; requires each
pinned SHA-256 to appear in the release SHA256SUMS.txt; requires every pinned
record to be listed in RECORDS in RECORDS order and to be the pinned every-2nd
pick of the gain-35 records; parses each header and requires 3 signals at
128 Hz, all format 80 in <rec>.dat, gain 35(-5)/mV, 8-bit ADC, ADC zero 0,
names III/V3/V5, the pinned checksums; requires .dat size == 3 x frames.
Writes download_inventory.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sharee_pins as P  # noqa: E402


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    args = ap.parse_args()
    d = args.download_dir

    for name, size, sha in (("RECORDS", P.RECORDS_BYTES, P.RECORDS_SHA256),
                            ("SHA256SUMS.txt", P.SHA256SUMS_BYTES, P.SHA256SUMS_SHA256)):
        if (d / name).stat().st_size != size or sha256(d / name) != sha:
            raise SystemExit(f"{name} pin mismatch")
    records = (d / "RECORDS").read_text().split()
    if len(records) != P.RECORDS_COUNT or len(set(records)) != len(records):
        raise SystemExit("RECORDS listing is not the pinned 139 unique records")
    sums = {}
    for line in (d / "SHA256SUMS.txt").read_text().splitlines():
        h, f = line.split()
        sums[f] = h
    gain35 = [r for r in records if r in set(P.GAIN35_RECORDS)]
    if gain35 != P.GAIN35_RECORDS:
        raise SystemExit("gain-35 record list is not in RECORDS order")
    positions = []
    total = 0
    for pin in P.record_rows():
        rec = pin["record"]
        positions.append(records.index(rec))
        hea, dat = d / f"{rec}.hea", d / f"{rec}.dat"
        if sums.get(f"{rec}.hea") != pin["hea_sha256"] or sums.get(f"{rec}.dat") != pin["dat_sha256"]:
            raise SystemExit(f"{rec}: pin not in release SHA256SUMS.txt")
        if hea.stat().st_size != pin["hea_bytes"] or sha256(hea) != pin["hea_sha256"]:
            raise SystemExit(f"{rec}.hea pin mismatch")
        if dat.stat().st_size != pin["dat_bytes"] or sha256(dat) != pin["dat_sha256"]:
            raise SystemExit(f"{rec}.dat pin mismatch")
        if pin["dat_bytes"] != P.NSIG * pin["frames"]:
            raise SystemExit(f"{rec}: .dat size != 3 x frames")
        lines = [ln for ln in hea.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
        head = lines[0].split()
        if head[0] != rec or head[1] != str(P.NSIG) or head[2] != P.SAMPLING_HZ or int(head[3]) != pin["frames"]:
            raise SystemExit(f"{rec}: header geometry {head[:4]}")
        sigs = [ln.split() for ln in lines[1:]]
        if len(sigs) != P.NSIG:
            raise SystemExit(f"{rec}: {len(sigs)} signal lines")
        for i, s in enumerate(sigs):
            if (s[0], s[1], s[2], s[3], s[4], " ".join(s[8:])) != (f"{rec}.dat", "80", P.GAIN_STRING, P.ADC_RES, P.ADC_ZERO, P.SIGNAL_NAMES[i]):
                raise SystemExit(f"{rec}: signal {i} {s}")
            if int(s[6]) != pin["checksums"][i]:
                raise SystemExit(f"{rec}: signal {i} checksum differs from pin")
        total += pin["dat_bytes"]
    if positions != sorted(positions):
        raise SystemExit("pinned records are not in RECORDS order")
    inv = {
        "dataset_id": P.DATASET_ID,
        "records": len(P.RECORDS),
        "dat_bytes_total": total,
        "frames_total": sum(p["frames"] for p in P.record_rows()),
    }
    (d / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")
    print(f"download check ok: {inv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
