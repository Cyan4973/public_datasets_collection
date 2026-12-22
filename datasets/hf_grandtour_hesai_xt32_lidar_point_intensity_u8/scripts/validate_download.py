#!/usr/bin/env python3
"""Semantic validation of the range-fetched GrandTour hesai_points members.

Usage: validate_download.py <missions.tsv> <download_dir>

For every pinned mission the header walk must have produced
walk/<mission>.targets.json (or .skip.json; at most MAX_SKIPPED_MISSIONS).
For every target: each fetched range must parse as exactly one regular tar
member with the expected name and size; the .zarray contracts must hold
(intensity '<f4' [N,69000] chunks [512,69000]; time '<f8' chunks [256,69000];
valid '<u4' [N,1] single chunk; blosc lz4 shuffle=1); every blosc frame must
decode with exact block tiling; and every sweep of the selected chunk must
satisfy the padding contract (valid count == non-zero time span, zeros beyond)
with all intensities exactly integral in 0..255. Writes ranges_sha256.tsv and
download_summary.json.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hz_zarr as hz  # noqa: E402
from derive import MAX_SKIPPED_MISSIONS, decode_mission, iter_sweeps, load_targets, range_path  # noqa: E402


def main() -> None:
    missions_tsv, ddir = Path(sys.argv[1]), Path(sys.argv[2])
    missions, targets, skipped = load_targets(missions_tsv, ddir)
    if len(skipped) > MAX_SKIPPED_MISSIONS:
        raise SystemExit(f"FATAL: {len(skipped)} missions skipped by the walk: {skipped}")
    ledger = []
    total = 0
    sweeps = 0
    for t in targets:
        try:
            dec = decode_mission(ddir, t)
            k = sum(1 for _ in iter_sweeps(t, dec))
        except hz.DecodeError as exc:
            raise SystemExit(f"FATAL: {t['mission']}: {exc}")
        sweeps += k
        for m in t["members"]:
            p = range_path(ddir, t["mission"], m["member"])
            buf = p.read_bytes()
            total += len(buf)
            ledger.append((p.name, len(buf), hashlib.sha256(buf).hexdigest()))
        print(f"validated {t['mission']} chunk={t['intensity_chunk']} rows={t['rows']} sweeps={k}", flush=True)
    with (ddir / "ranges_sha256.tsv").open("w") as f:
        f.write("file\tbytes\tsha256\n")
        for row in ledger:
            f.write(f"{row[0]}\t{row[1]}\t{row[2]}\n")
    summary = {"missions_pinned": len(missions), "missions_walked": len(targets),
               "missions_skipped": skipped, "members": len(ledger), "range_bytes": total,
               "sweeps_checked": sweeps}
    (ddir / "download_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"download_validation=ok missions={len(targets)}/{len(missions)} members={len(ledger)} "
          f"range_bytes={total} sweeps={sweeps}")


if __name__ == "__main__":
    main()
