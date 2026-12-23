#!/usr/bin/env python3
"""Resolve the pinned HDCV file selection (documentation tool used by discover.sh).

Inputs: the Dataverse dataset JSON and the first 8 KiB of every .hdcv datafile.
Keeps files whose INI config matches the standard acquisition setup at
Analog-in-0 gain 1000 and whose size is an exact whole number of 850-point
scans; then, per experiment-day directory, picks the largest number k of
evenly spaced files (in label order, so conditions are spread) whose total
size fits the per-directory budget. Output rows are sorted by datafile id.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hdcv  # noqa: E402

BUDGET_PER_DIR = 25_000_000


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-json", required=True)
    ap.add_argument("--header-dir", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--budget-per-dir", type=int, default=BUDGET_PER_DIR)
    args = ap.parse_args()

    files = json.load(open(args.dataset_json))["data"]["latestVersion"]["files"]
    by_dir: dict[str, list[dict]] = collections.defaultdict(list)
    rejected = collections.Counter()
    for f in files:
        if not f["label"].endswith(".hdcv"):
            continue
        df = f["dataFile"]
        head = (Path(args.header_dir) / f"{df['id']}.bin").read_bytes()
        cfg_text, cfg_end = hdcv.parse_config_block(head)
        cfg = hdcv.parse_ini(cfg_text)
        problems = hdcv.config_problems(cfg)
        if problems:
            rejected["config:" + problems[0]] += 1
            continue
        rem = df["filesize"] - cfg_end - hdcv.WAVEFORM_SECTION_BYTES - hdcv.DIMS_BYTES
        n_scans, extra = divmod(rem, hdcv.SCAN_BYTES)
        if extra or n_scans < 1:
            rejected["layout"] += 1
            continue
        by_dir[f["directoryLabel"]].append(
            {
                "id": df["id"],
                "size": df["filesize"],
                "md5": df["md5"],
                "n_scans": n_scans,
                "cfg_end": cfg_end,
                "dir": f["directoryLabel"],
                "label": f["label"],
            }
        )
    chosen = []
    for d, items in sorted(by_dir.items()):
        items.sort(key=lambda r: (r["label"].casefold(), r["id"]))
        best: list[dict] = []
        for k in range(len(items), 0, -1):
            idx = sorted({round(i * (len(items) - 1) / (k - 1)) if k > 1 else 0 for i in range(k)})
            sel = [items[i] for i in idx]
            if sum(r["size"] for r in sel) <= args.budget_per_dir:
                best = sel
                break
        chosen.extend(best)
        print(f"{d}: eligible={len(items)} chosen={len(best)} bytes={sum(r['size'] for r in best)}", file=sys.stderr)
    chosen.sort(key=lambda r: r["id"])
    with open(args.output, "w", encoding="utf-8") as out:
        out.write("datafile_id\tfilesize\tmd5\tn_scans\tdirectory\tlabel\n")
        for r in chosen:
            out.write(f"{r['id']}\t{r['size']}\t{r['md5']}\t{r['n_scans']}\t{r['dir']}\t{r['label']}\n")
    print(
        f"chosen={len(chosen)} bytes={sum(r['size'] for r in chosen)} scans={sum(r['n_scans'] for r in chosen)} rejected={dict(rejected)}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
