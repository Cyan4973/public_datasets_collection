#!/usr/bin/env python3
"""Deterministic sample selection for S-BIAD1636 HydraHarp PTU photon streams.

Input: Study_component_1_file_list_final_2.json (BioStudies file list).
Rule:
  * keep only donor-channel acquisitions: paths ending in '_y.ptu' inside a
    'Study_component_1/<session>.sptw/' directory ('_r.ptu' mCherry files have
    unsynchronised, uniform microtimes and are excluded);
  * require the file-list attributes Laser '485', Laser pulse rate '32 MHz',
    Frame size '256x256', Filter '534/30' (one acquisition regime);
  * per .sptw session, take the 2 smallest files with size >= 10,000,000 bytes
    (ties broken by path). Small files (<10 MB) are aborted / near-empty scans.
Output: TSV on stdout (session, file_name, rel_path, size_bytes, sha256).
sha256 is '-' until pinned (filled by scripts/selection.tsv maintainers from
the first driver download log).

Usage: discover_selection.py FILE_LIST_JSON [EXISTING_SELECTION_TSV]
If EXISTING_SELECTION_TSV is given, its sha256 column is carried over.
"""
import collections
import json
import sys

MIN_SIZE = 10_000_000
PER_SESSION = 2
REQUIRED_ATTRS = {
    "Laser": "485",
    "Laser pulse rate": "32 MHz",
    "Frame size": "256x256",
    "Filter": "534/30",
}


def select(file_list):
    sessions = collections.defaultdict(list)
    for entry in file_list:
        path = entry.get("path", "")
        parts = path.split("/")
        if len(parts) != 3 or parts[0] != "Study_component_1":
            continue
        if not parts[1].endswith(".sptw") or not parts[2].endswith("_y.ptu"):
            continue
        attrs = {a.get("name"): a.get("value") for a in entry.get("attributes", [])}
        if any(attrs.get(k) != v for k, v in REQUIRED_ATTRS.items()):
            continue
        sessions[parts[1]].append((int(entry["size"]), path))
    rows = []
    for session in sorted(sessions):
        cands = sorted(c for c in sessions[session] if c[0] >= MIN_SIZE)[:PER_SESSION]
        for size, path in sorted(cands, key=lambda c: c[1]):
            rows.append((session, path.split("/")[-1], path, size))
    return rows


def main():
    with open(sys.argv[1], encoding="utf-8") as fh:
        file_list = json.load(fh)
    pinned = {}
    if len(sys.argv) > 2:
        with open(sys.argv[2], encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("#") or line.startswith("session\t") or not line.strip():
                    continue
                f = line.rstrip("\n").split("\t")
                pinned[f[2]] = f[4]
    print("session\tfile_name\trel_path\tsize_bytes\tsha256")
    for session, name, path, size in select(file_list):
        print(f"{session}\t{name}\t{path}\t{size}\t{pinned.get(path, '-')}")


if __name__ == "__main__":
    main()
