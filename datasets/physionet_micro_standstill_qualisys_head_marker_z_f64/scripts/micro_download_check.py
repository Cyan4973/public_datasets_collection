#!/usr/bin/env python3
"""Semantic validation of the MICRO downloads: release SHA256SUMS.txt pins and
listed entries, LICENSE.txt, every TSV (size, SHA-256, QTM header, column-name
row, NO_OF_FRAMES data rows of 3-decimal tokens). Writes download_inventory.json."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import micro_pins as P  # noqa: E402
import micro_qtm as Q  # noqa: E402


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    args = ap.parse_args()
    d = args.download_dir

    inventory = {"dataset_id": P.DATASET_ID, "releases": {}, "tsv": []}
    for year, rel in P.RELEASES.items():
        sums = d / year / "SHA256SUMS.txt"
        if sums.stat().st_size != rel["sums_bytes"] or sha256(sums) != rel["sums_sha256"]:
            raise SystemExit(f"{sums}: size/SHA-256 differs from pin")
        listed = {}
        for line in sums.read_text("ascii").splitlines():
            digest, _, name = line.partition(" ")
            listed[name.strip()] = digest
        lic = d / year / "LICENSE.txt"
        if lic.stat().st_size != P.LICENSE_BYTES or sha256(lic) != P.LICENSE_SHA256:
            raise SystemExit(f"{lic}: size/SHA-256 differs from pin")
        if listed.get("LICENSE.txt") != P.LICENSE_SHA256:
            raise SystemExit(f"{sums}: LICENSE.txt digest differs from pin")
        text = lic.read_text("utf-8")
        if not text.startswith("Creative Commons Attribution 4.0 International Public License"):
            raise SystemExit(f"{lic}: not the CC BY 4.0 legal code")
        data_entries = {k: v for k, v in listed.items() if k.startswith(rel["data_dir"] + "/") and k.endswith(".tsv")}
        pinned = {p["sums_path"]: p["sha256"] for p in P.tsv_rows() if p["year"] == year}
        if data_entries != pinned:
            raise SystemExit(f"{sums}: TSV entries differ from pins: listed {sorted(data_entries)} pinned {sorted(pinned)}")
        inventory["releases"][year] = {"sha256sums": rel["sums_sha256"], "tsv_listed": len(data_entries)}

    total_markers = 0
    for pin in P.tsv_rows():
        path = d / pin["file"]
        if path.stat().st_size != pin["size"] or sha256(path) != pin["sha256"]:
            raise SystemExit(f"{pin['file']}: size/SHA-256 differs from pin")
        parsed = Q.parse_tsv(path.read_bytes().decode("ascii"), pin)
        n = len(parsed["z"])
        total_markers += n
        inventory["tsv"].append({"file": pin["file"], "bytes": pin["size"], "sha256": pin["sha256"],
                                 "frames": parsed["frames"], "markers": parsed["markers"],
                                 "participant_markers": n})
        print(f"ok {pin['file']}: {parsed['frames']} frames, {len(parsed['markers'])} markers, {n} participant")
    if total_markers != P.TOTAL_PARTICIPANT_MARKERS:
        raise SystemExit(f"participant marker total {total_markers} != {P.TOTAL_PARTICIPANT_MARKERS}")
    inventory["participant_marker_sessions"] = total_markers
    inventory["tsv_bytes"] = P.TOTAL_TSV_BYTES
    (d / "download_inventory.json").write_text(json.dumps(inventory, indent=1, sort_keys=True) + "\n")
    print(f"download check ok: {len(inventory['tsv'])} TSVs, {P.TOTAL_TSV_BYTES} bytes, {total_markers} participant marker sessions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
