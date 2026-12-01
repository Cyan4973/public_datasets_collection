#!/usr/bin/env python3
"""Validate the downloaded mmgdb 1.0.0 files and write download_inventory.json.

Checks every RECORDS entry (except 'sensorpositions') against SHA256SUMS.txt,
parses each header, and requires .dat size == nsig * frames * 2 plus the pinned
aggregate record, byte and frame counts. Files with a bad checksum are deleted
so a re-run of download.sh fetches them again.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mmg_common as common  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", required=True, type=Path)
    parser.add_argument("--expect-records", type=int, default=common.EXPECTED_RECORDS)
    parser.add_argument("--expect-dat-bytes", type=int, default=common.EXPECTED_DAT_BYTES)
    parser.add_argument("--expect-frames", type=int, default=common.EXPECTED_FRAMES)
    args = parser.parse_args()
    root: Path = args.download_dir

    sums = common.read_sha256sums(root / "SHA256SUMS.txt")
    if common.sha256_file(root / "RECORDS") != sums.get("RECORDS"):
        raise SystemExit("RECORDS does not match SHA256SUMS.txt")
    records = common.read_records(root / "RECORDS")
    if len(records) != args.expect_records:
        raise SystemExit(f"expected {args.expect_records} recordings, RECORDS lists {len(records)}")

    inventory = []
    bad = []
    total_dat = total_frames = 0
    for record in records:
        for suffix in (".hea", ".dat"):
            path = root / f"{record}{suffix}"
            if not path.is_file():
                raise SystemExit(f"missing {path}")
            if common.sha256_file(path) != sums.get(path.name):
                bad.append(path)
        if bad:
            continue
        header = common.parse_header(root / f"{record}.hea", record)
        dat = root / f"{record}.dat"
        size = dat.stat().st_size
        expected = header["nsig"] * header["frames"] * 2
        if size != expected:
            raise SystemExit(f"{dat}: size {size} != nsig*frames*2 = {expected}")
        total_dat += size
        total_frames += header["frames"]
        inventory.append(
            {
                "record": record,
                "nsig": header["nsig"],
                "frames": header["frames"],
                "dat_bytes": size,
                "dat_sha256": sums[dat.name],
                "hea_sha256": sums[f"{record}.hea"],
            }
        )
    if bad:
        for path in bad:
            print(f"checksum mismatch, deleting {path}", file=sys.stderr)
            path.unlink()
        raise SystemExit(f"{len(bad)} files failed SHA256SUMS.txt; re-run download.sh")
    if total_dat != args.expect_dat_bytes or total_frames != args.expect_frames:
        raise SystemExit(f"aggregate mismatch: dat bytes {total_dat} (want {args.expect_dat_bytes}), frames {total_frames} (want {args.expect_frames})")

    out = {"dataset_id": common.DATASET_ID, "records": inventory, "dat_bytes": total_dat, "frames": total_frames}
    (root / "download_inventory.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"validated {len(inventory)} recordings, {total_dat} dat bytes, {total_frames} frames")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
