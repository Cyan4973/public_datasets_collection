#!/usr/bin/env python3
"""Validate the CEBS download semantically and write download_inventory.json.

Checks: SHA256SUMS.txt entry count; RECORDS against SHA256SUMS; the upstream
b/p duplication pattern (b002-b020.dat identical to p002-p020.dat, b001 and
p001 distinct); every kept .hea/.dat against SHA256SUMS; header layout
(4 signals I, II, RESP, SCG at 5000 Hz, format 16); .dat size equal to
frames x 8; all four WFDB signal checksums of every kept record; and, for
each duplicated pair, that the shared data matches the p header's checksums
and not the b header's (so the p header is the one describing the data).
"""
from __future__ import annotations

import argparse
import json
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cebs_common import (  # noqa: E402
    BYTES_PER_FRAME,
    DUPLICATE_PAIRS,
    EXPECTED_DAT_BYTES,
    EXPECTED_FRAMES,
    EXPECTED_HEA_BYTES,
    EXPECTED_RECORDS_ENTRIES,
    EXPECTED_SHA256_ENTRIES,
    KEPT_RECORDS,
    RECORDS_SHA256,
    SIGNAL_COUNT,
    parse_header,
    read_sha256sums,
    sha256_file,
    wfdb_checksum,
)


def fail(message: str) -> None:
    raise SystemExit(f"validate_download: {message}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    args = parser.parse_args()
    root: Path = args.download_dir.resolve()

    sums = read_sha256sums(root / "SHA256SUMS.txt")
    if len(sums) != EXPECTED_SHA256_ENTRIES:
        fail(f"SHA256SUMS.txt has {len(sums)} entries, expected {EXPECTED_SHA256_ENTRIES}")
    if sha256_file(root / "RECORDS") != RECORDS_SHA256 or sums.get("RECORDS") != RECORDS_SHA256:
        fail("RECORDS does not match its pinned sha256")
    records = [line.strip() for line in (root / "RECORDS").read_text(encoding="ascii").splitlines() if line.strip()]
    if len(records) != EXPECTED_RECORDS_ENTRIES or len(set(records)) != len(records):
        fail(f"RECORDS lists {len(records)} entries")
    missing = [r for r in KEPT_RECORDS if r not in records]
    if missing:
        fail(f"kept records missing from RECORDS: {missing}")

    for b_name, p_name in DUPLICATE_PAIRS:
        if sums[f"{b_name}.dat"] != sums[f"{p_name}.dat"]:
            fail(f"{b_name}.dat and {p_name}.dat are no longer identical upstream; re-evaluate record selection")
    if sums["b001.dat"] == sums["p001.dat"]:
        fail("b001.dat and p001.dat unexpectedly identical")

    inventory_records = []
    data_checksums: dict[str, list[int]] = {}
    dat_bytes = hea_bytes = 0
    for record_id in KEPT_RECORDS:
        hea = root / f"{record_id}.hea"
        dat = root / f"{record_id}.dat"
        hea_sha = sha256_file(hea)
        dat_sha = sha256_file(dat)
        if hea_sha != sums[f"{record_id}.hea"]:
            fail(f"{hea.name}: sha256 mismatch")
        if dat_sha != sums[f"{record_id}.dat"]:
            fail(f"{dat.name}: sha256 mismatch")
        header = parse_header(hea, record_id)
        frames = int(header["frames"])
        if frames != EXPECTED_FRAMES[record_id]:
            fail(f"{record_id}: frames {frames} != {EXPECTED_FRAMES[record_id]}")
        size = dat.stat().st_size
        if size != frames * BYTES_PER_FRAME:
            fail(f"{record_id}: .dat size {size} != frames x {BYTES_PER_FRAME}")
        words = array("h")
        words.frombytes(dat.read_bytes())
        if sys.byteorder != "little":
            words.byteswap()
        checksums = [wfdb_checksum(words[i::SIGNAL_COUNT]) for i in range(SIGNAL_COUNT)]
        for signal in header["signals"]:
            if checksums[int(signal["index"])] != int(signal["checksum"]):
                fail(f"{record_id}: WFDB checksum mismatch for signal {signal['name']}")
        data_checksums[record_id] = checksums
        dat_bytes += size
        hea_bytes += hea.stat().st_size
        inventory_records.append({
            "record_id": record_id,
            "header_file": hea.name,
            "data_file": dat.name,
            "header_sha256": hea_sha,
            "data_sha256": dat_sha,
            "frames": frames,
        })
        del words

    # Evidence for the selection: the shared bNNN/pNNN data matches the p
    # header's checksums, not the b header's.
    pair_evidence = []
    for b_name, p_name in DUPLICATE_PAIRS:
        b_header = root / "duplicate_b_headers" / f"{b_name}.hea"
        if sha256_file(b_header) != sums[f"{b_name}.hea"]:
            fail(f"{b_header.name}: sha256 mismatch")
        b_checksums = [int(s["checksum"]) for s in parse_header(b_header, b_name)["signals"]]
        if b_checksums == data_checksums[p_name]:
            fail(f"{b_name}.hea now matches the shared data; re-evaluate record selection")
        pair_evidence.append({"b_record": b_name, "p_record": p_name, "b_header_checksums": b_checksums,
                              "data_checksums": data_checksums[p_name]})

    if dat_bytes != EXPECTED_DAT_BYTES or hea_bytes != EXPECTED_HEA_BYTES:
        fail(f"byte totals changed: dat={dat_bytes} hea={hea_bytes}")

    inventory = {
        "records": inventory_records,
        "data_bytes": dat_bytes,
        "header_bytes": hea_bytes,
        "duplicate_pairs": pair_evidence,
    }
    (root / "download_inventory.json").write_text(json.dumps(inventory, indent=1) + "\n", encoding="utf-8")
    print(f"validate_download ok: {len(inventory_records)} records, {dat_bytes} .dat bytes, "
          f"{len(pair_evidence)} b/p duplicate pairs confirmed (data matches the p header)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
