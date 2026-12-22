#!/usr/bin/env python3
"""Select the pinned replay subset from HF tree-API pages (see discover.sh).

Universe (identical to the accepted hf_slippi_melee_gcc_raw_stick_x_i8
recipe): every *.slp Git-LFS file at the pinned revision, de-duplicated by
LFS SHA-256 (each game is stored once per character directory), files below
200,000 bytes dropped, the remainder sorted by LFS SHA-256.

The accepted stick-X recipe took 1,200 of these at indices
a_i = round(i*(n-1)/1199). This recipe takes the midpoints
m_i = (a_i + a_{i+1}) // 2 for i = 0..1198 (1,199 picks), i.e. the replays
half-way between consecutive stick-X picks in the same content-hash order.
That is again an unbiased spread over the ~94k-game population (the order is
independent of character, event and player) and is disjoint from the
stick-X selection by construction. Disjointness is additionally asserted
against the stick-X sources.tsv (copied here as excluded_stick_x_sources.tsv):
the script fails if any picked SHA-256 appears there, or if the recomputed
stick-X picks do not reproduce that file exactly.
"""
import argparse
import collections
import glob
import json
import os
import urllib.parse

PRIOR_COUNT = 1200
MIN_SIZE = 200_000  # smaller files cannot hold a >=30 s two-player game
BASE = "https://huggingface.co/datasets/erickfm/slippi-public-dataset-v3.7/resolve/"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", required=True)
    ap.add_argument("--revision", required=True)
    ap.add_argument("--exclude", required=True, help="stick-X sources.tsv")
    ap.add_argument("--out", required=True)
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
                non_lfs += 1
                continue
            oid, size = lfs["oid"], int(lfs["size"])
            if int(entry["size"]) != size:
                raise SystemExit(f"size mismatch in listing for oid {oid}")
            by_oid.setdefault(oid, []).append((entry["path"], size))
    unique = sorted(by_oid)
    eligible = [oid for oid in unique if by_oid[oid][0][1] >= MIN_SIZE]
    n = len(eligible)
    prior = [round(i * (n - 1) / (PRIOR_COUNT - 1)) for i in range(PRIOR_COUNT)]

    with open(args.exclude, encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        excluded = [dict(zip(hdr, line.rstrip("\n").split("\t")))["sha256"] for line in fh]
    if [eligible[i] for i in prior] != excluded:
        raise SystemExit("recomputed stick-X picks do not reproduce the excluded sources.tsv")
    excluded_set = set(excluded)

    picks = [(prior[i] + prior[i + 1]) // 2 for i in range(PRIOR_COUNT - 1)]
    if len(set(picks)) != len(picks) or set(picks) & set(prior):
        raise SystemExit("selection collision")
    chars = collections.Counter()
    total = 0
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("replay_key\trepo_path\tsize_bytes\tsha256\turl\n")
        for k, idx in enumerate(picks):
            oid = eligible[idx]
            if oid in excluded_set:
                raise SystemExit(f"picked replay {oid} is in the stick-X selection")
            paths = sorted(by_oid[oid])
            path, size = paths[0]
            for p in paths:
                chars[p[0].split("/")[0]] += 1
            url = BASE + args.revision + "/" + urllib.parse.quote(path)
            fh.write(f"d{k:04d}_{oid[:12]}\t{path}\t{size}\t{oid}\t{url}\n")
            total += size
    print(json.dumps({
        "slp_files": files, "non_lfs_skipped": non_lfs, "unique_replays": len(unique), "eligible": n,
        "below_min_size": len(unique) - n, "selected": len(picks), "selected_bytes": total,
        "excluded_stick_x_replays": len(excluded_set), "overlap_with_stick_x": 0,
        "selected_character_dir_memberships": dict(sorted(chars.items())),
    }, indent=1))


if __name__ == "__main__":
    main()
