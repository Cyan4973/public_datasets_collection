#!/usr/bin/env python3
"""Select the pinned replay subset from HF tree-API pages (see discover.sh).

Universe: every *.slp file at the pinned revision. Each game is stored once
per character directory (twice for a two-character game), so files are
de-duplicated by Git-LFS SHA-256 (identical bytes); the lexicographically
first repo path is kept as the download path. The unique replays are sorted
by LFS SHA-256 (a deterministic, content-derived order that is independent of
character, tournament and player) and COUNT of them are taken at even
intervals round(i*(n-1)/(COUNT-1)). This is an unbiased spread over the whole
~95k-game population, so the character mix follows the population.
"""
import argparse
import collections
import glob
import json
import os
import urllib.parse

COUNT = 1200
MIN_SIZE = 200_000  # smaller files cannot hold a >=30 s two-player game


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", required=True)
    ap.add_argument("--revision", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--count", type=int, default=COUNT)
    args = ap.parse_args()

    by_oid: dict[str, list] = {}
    files = 0
    non_lfs = 0
    for page in sorted(glob.glob(os.path.join(args.pages, "*.json"))):
        for entry in json.load(open(page, encoding="utf-8")):
            if entry.get("type") != "file" or not entry["path"].endswith(".slp"):
                continue
            files += 1
            lfs = entry.get("lfs")
            if not lfs:
                # 32 tiny (<100 KB) files are stored as plain git blobs; they
                # are below MIN_SIZE anyway and carry no LFS SHA-256 to pin.
                non_lfs += 1
                continue
            oid, size = lfs["oid"], int(lfs["size"])
            if int(entry["size"]) != size:
                raise SystemExit(f"size mismatch in listing for oid {oid}")
            by_oid.setdefault(oid, []).append((entry["path"], size))
    unique = sorted(by_oid)
    eligible = [oid for oid in unique if by_oid[oid][0][1] >= MIN_SIZE]
    n = len(eligible)
    picks = sorted({round(i * (n - 1) / (args.count - 1)) for i in range(args.count)})
    if len(picks) != args.count:
        raise SystemExit("selection collision")
    chars = collections.Counter()
    total = 0
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("replay_key\trepo_path\tsize_bytes\tsha256\turl\n")
        for k, idx in enumerate(picks):
            oid = eligible[idx]
            paths = sorted(by_oid[oid])
            path, size = paths[0]
            for p in paths:
                chars[p[0].split("/")[0]] += 1
            url = ("https://huggingface.co/datasets/erickfm/slippi-public-dataset-v3.7/resolve/"
                   + args.revision + "/" + urllib.parse.quote(path))
            fh.write(f"g{k:04d}_{oid[:12]}\t{path}\t{size}\t{oid}\t{url}\n")
            total += size
    sizes = [by_oid[o][0][1] for o in unique]
    print(json.dumps({
        "slp_files": files, "non_lfs_skipped": non_lfs, "unique_replays": len(unique), "eligible": n,
        "below_min_size": len(unique) - n, "min_size": min(sizes), "max_size": max(sizes),
        "selected": len(picks), "selected_bytes": total,
        "selected_character_dir_memberships": dict(sorted(chars.items())),
    }, indent=1))


if __name__ == "__main__":
    main()
