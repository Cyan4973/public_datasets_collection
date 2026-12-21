#!/usr/bin/env python3
"""Regenerate selection.tsv / excluded.tsv from the pinned mirror listing.

Inputs (fetched by discover.sh, never by download.sh): the Hugging Face tree
listing of the pinned revision and the mirror's SHA256SUMS.txt. Rows are the
per-cell Arbin CSVs of the four closed-loop-optimization rounds Batch_oed_0..3,
ordered by batch then numeric channel. Files listed in EXCLUDE are written to
excluded.tsv with their reason instead.
"""
import json
import re
import sys

EXCLUDE = {
    "source_files/data_csv/Batch_oed_0/2018-08-28_oed_0_CH17.csv":
        "aborted test that never completed a cycle: 4,453 rows, all Cycle_Index 0; 181 initial rest rows then 4,272 rows of the first 1C discharge stuck in its 2.0 V CV hold (about 11.5 h); no fast-charge step",
    "source_files/data_csv/Batch_oed_0/2018-08-28_oed_0_CH27.csv":
        "aborted test that never completed a cycle: 8,507 rows, all Cycle_Index 0; rest, first discharge, one fast-charge sequence, then 7,790 rows stuck in Step_Index 8 (3.6 V CV, charge capacity 6.47 Ah on a 1.1 Ah cell); no completed cycle",
}
PATTERN = re.compile(r"source_files/data_csv/Batch_oed_([0-3])/(\d{4}-\d\d-\d\d)_oed_\1_CH(\d+)\.csv")


def main() -> int:
    tree_path, sums_path, sel_out, exc_out = sys.argv[1:5]
    sums = {}
    for line in open(sums_path, encoding="utf-8"):
        digest, path = line.rstrip("\n").split("  ", 1)
        sums[path] = digest
    rows = []
    for entry in json.load(open(tree_path, encoding="utf-8")):
        path = entry["path"]
        if entry.get("type") != "file" or not path.startswith("source_files/data_csv/Batch_oed_"):
            continue
        m = PATTERN.fullmatch(path)
        if not m:
            raise SystemExit(f"unexpected file name {path}")
        lfs = entry.get("lfs") or {}
        if lfs.get("oid") and lfs["oid"] != sums[path]:
            raise SystemExit(f"LFS oid differs from SHA256SUMS for {path}")
        rows.append((int(m.group(1)), int(m.group(3)), m.group(2), path, entry["size"], sums[path]))
    rows.sort()
    if len(set(r[5] for r in rows)) != len(rows):
        raise SystemExit("duplicate content among selected CSVs")
    with open(sel_out, "w", encoding="utf-8") as sel, open(exc_out, "w", encoding="utf-8") as exc:
        sel.write("sample_id\tbatch\tchannel\ttest_date\trepo_path\tsize_bytes\tsha256\n")
        exc.write("repo_path\tsize_bytes\tsha256\treason\n")
        for batch, channel, date, path, size, digest in rows:
            if path in EXCLUDE:
                exc.write(f"{path}\t{size}\t{digest}\t{EXCLUDE[path]}\n")
                continue
            sel.write(f"oed_{batch}_CH{channel:02d}\toed_{batch}\t{channel}\t{date}\t{path}\t{size}\t{digest}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
