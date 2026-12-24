#!/usr/bin/env python3
"""Validate the live pollen dataset list and report drift against the pin.

Usage: list_drift.py <list.json.gz> <pollen_dataset_ids.tsv> <report.tsv>

Exits 1 when the list payload is invalid (status not 'success', no datasets).
Drift (ids added upstream or missing upstream) is reported, never fatal: the
recipe always fetches the pinned ids.
"""
import gzip
import json
import sys


def main() -> None:
    list_path, pin_path, report_path = sys.argv[1:4]
    with open(list_path, "rb") as handle:
        raw = handle.read()
    body = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    doc = json.loads(body)
    if doc.get("status") != "success" or not isinstance(doc.get("data"), list) or not doc["data"]:
        print("invalid dataset list payload", file=sys.stderr)
        sys.exit(1)
    live = set()
    for entry in doc["data"]:
        for dataset in (entry.get("site") or {}).get("datasets") or []:
            if dataset.get("datasettype") == "pollen":
                live.add(int(dataset["datasetid"]))
    if len(live) < 1000:
        print(f"implausibly small live pollen list: {len(live)}", file=sys.stderr)
        sys.exit(1)
    pinned = set()
    with open(pin_path, encoding="utf-8") as handle:
        next(handle)
        for line in handle:
            if line.strip():
                pinned.add(int(line.split("\t", 1)[0]))
    added = sorted(live - pinned)
    removed = sorted(pinned - live)
    with open(report_path, "w", encoding="utf-8") as handle:
        handle.write("kind\tdatasetid\n")
        for value in added:
            handle.write(f"added_upstream_not_pinned\t{value}\n")
        for value in removed:
            handle.write(f"pinned_missing_upstream\t{value}\n")
    print(f"live_pollen={len(live)} pinned={len(pinned)} added_upstream={len(added)} missing_upstream={len(removed)}")


if __name__ == "__main__":
    main()
