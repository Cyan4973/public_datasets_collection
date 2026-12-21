#!/usr/bin/env python3
"""Semantic validation of the range-fetched GrandTour joint-position members.

Usage: validate_download.py <missions.tsv> <download_dir>

For every pinned mission: the header walk must have produced either
walk/<mission>.targets.json (12 actuators) or walk/<mission>.skip.json. For
every target: the fetched range must parse as exactly one regular tar member
with the expected name and size, the pinned .zarray contract must hold
('<f8', [N], one chunk, blosc lz4 shuffle=1), and the blosc frame must decode
(data blocks decoded; zero padding validated). Writes ranges_sha256.tsv and
download_summary.json.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gt_zarr as gz  # noqa: E402

MAX_SKIPPED_MISSIONS = 4


def range_path(ddir: Path, t: dict) -> Path:
    return ddir / "ranges" / f"{t['mission']}_{t['actuator']}.tarrange"


def load_targets(missions_tsv: Path, ddir: Path):
    missions = [r["mission"] for r in csv.DictReader(open(missions_tsv), delimiter="\t")]
    targets, skipped = [], []
    for m in missions:
        tj, sj = ddir / "walk" / f"{m}.targets.json", ddir / "walk" / f"{m}.skip.json"
        if tj.exists():
            ts = json.loads(tj.read_text())
            if [t["actuator"] for t in ts] != [f"{i:02d}" for i in range(12)]:
                raise SystemExit(f"FATAL: {m}: targets do not list actuators 00..11")
            targets += ts
        elif sj.exists():
            skipped.append(json.loads(sj.read_text()))
        else:
            raise SystemExit(f"FATAL: {m}: header walk missing (rerun download.sh)")
    return missions, targets, skipped


def main() -> None:
    missions_tsv, ddir = Path(sys.argv[1]), Path(sys.argv[2])
    missions, targets, skipped = load_targets(missions_tsv, ddir)
    if len(skipped) > MAX_SKIPPED_MISSIONS:
        raise SystemExit(f"FATAL: {len(skipped)} missions skipped by the walk: {skipped}")
    ledger = []
    total = 0
    for t in targets:
        p = range_path(ddir, t)
        buf = p.read_bytes()
        want = t["chunk_data_offset"] + t["chunk_size"] - t["chunk_header_start"]
        if len(buf) != want:
            raise SystemExit(f"FATAL: {p.name}: {len(buf)} bytes, expected {want}")
        try:
            frame = bytes(gz.parse_member_range(buf, t["chunk_member"]))
            n, chunk, fill = gz.check_zarray(t["zarray"])
            if n != t["n"] or chunk != t["chunk"] or len(frame) != t["chunk_size"]:
                raise gz.DecodeError("walk metadata inconsistent with .zarray")
            raw, _ = gz.decode_f8_chunk(frame, n, chunk)
        except gz.DecodeError as exc:
            raise SystemExit(f"FATAL: {p.name}: {exc}")
        if len(raw) != n * 8:
            raise SystemExit(f"FATAL: {p.name}: decoded {len(raw)} bytes")
        total += len(buf)
        ledger.append((p.name, len(buf), hashlib.sha256(buf).hexdigest()))
    with (ddir / "ranges_sha256.tsv").open("w") as f:
        f.write("file\tbytes\tsha256\n")
        for row in ledger:
            f.write(f"{row[0]}\t{row[1]}\t{row[2]}\n")
    summary = {"missions_pinned": len(missions), "missions_walked": len(missions) - len(skipped),
               "missions_skipped": skipped, "members": len(targets), "range_bytes": total}
    (ddir / "download_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"download_validation=ok missions={summary['missions_walked']}/{len(missions)} "
          f"members={len(targets)} range_bytes={total}")


if __name__ == "__main__":
    main()
