#!/usr/bin/env python3
"""Validate the downloaded RR files and write download_inventory.json.

Re-checks the pinned SHA256SUMS.txt, the sha256 of LICENSE.txt and of every
subject file, the pinned file count and total byte count, and parses every
subject file with the strict parser (positive integers <= 65535 only), so a
semantically invalid payload fails the download rather than the build.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rr_common import (  # noqa: E402
    EXPECTED_FILES,
    EXPECTED_SOURCE_BYTES,
    MIN_VALUES,
    SHA256SUMS_SHA256,
    parse_rr_text,
    read_sums,
    sha256_file,
    subject_files,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    args = parser.parse_args()
    download_dir: Path = args.download_dir.resolve()
    sums_path = download_dir / "SHA256SUMS.txt"
    if sha256_file(sums_path) != SHA256SUMS_SHA256:
        raise SystemExit("SHA256SUMS.txt does not match the pinned sha256")
    sums = read_sums(sums_path)
    if sha256_file(download_dir / "LICENSE.txt") != sums.get("LICENSE.txt"):
        raise SystemExit("LICENSE.txt does not match SHA256SUMS.txt")
    names = subject_files(sums)
    if len(names) != EXPECTED_FILES:
        raise SystemExit(f"expected {EXPECTED_FILES} subject files, found {len(names)}")

    files = []
    total_bytes = 0
    total_values = 0
    global_min = 65536
    global_max = 0
    for name in names:
        path = download_dir / "rr" / name
        if not path.is_file():
            raise SystemExit(f"missing {path}")
        sha = sha256_file(path)
        if sha != sums[name]:
            raise SystemExit(f"{name}: sha256 {sha} != {sums[name]}")
        data = path.read_bytes()
        values = parse_rr_text(data, name)
        if len(values) < MIN_VALUES:
            raise SystemExit(f"{name}: only {len(values)} values")
        total_bytes += len(data)
        total_values += len(values)
        global_min = min(global_min, min(values))
        global_max = max(global_max, max(values))
        files.append({
            "subject_id": name[:-4],
            "file": f"rr/{name}",
            "sha256": sha,
            "size_bytes": len(data),
            "value_count": len(values),
        })
    if total_bytes != EXPECTED_SOURCE_BYTES:
        raise SystemExit(f"subject file bytes {total_bytes} != pinned {EXPECTED_SOURCE_BYTES}")

    inventory = {
        "dataset_id": "physionet_rr_healthy_holter_intervals_u16",
        "sha256sums_sha256": SHA256SUMS_SHA256,
        "file_count": len(files),
        "source_bytes": total_bytes,
        "value_count": total_values,
        "minimum": global_min,
        "maximum": global_max,
        "files": files,
    }
    out = download_dir / "download_inventory.json"
    tmp = out.with_suffix(".json.part")
    tmp.write_text(json.dumps(inventory, indent=1) + "\n", encoding="utf-8")
    tmp.replace(out)
    print(
        f"validated {len(files)} subject files, {total_bytes} bytes, {total_values} RR values, "
        f"range {global_min}..{global_max} ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
