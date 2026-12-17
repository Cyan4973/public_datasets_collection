#!/usr/bin/env python3
"""Resolve the pinned Thingi10K binary-STL selection into sources.tsv.

Discovery only (not part of download/build). Network I/O goes through curl.

Usage: python3 -I discover.py <work_dir> <out_sources_tsv>

Steps:
  1. curl the two metadata CSVs and every page of the HF tree listing of
     raw_meshes/ at the pinned commit (sizes + LFS sha256).
  2. Candidate files: input_summary License AND contextual_data License both in
     the permissive set; extension .stl; size consistent with a binary STL
     (size - 84) % 50 == 0; facets in [MIN_FACETS, cap]; size <= MAX_FILE_BYTES.
  3. Per thing (ascending thing id), walk candidates by ascending file id;
     skip sha256 already selected; range-GET bytes 0-83 and accept the first
     file whose uint32 facet count at offset 80 satisfies 84 + 50*n == size.
"""
import csv
import json
import os
import re
import struct
import subprocess
import sys
from collections import defaultdict

REPO = "Thingi10K/Thingi10K"
COMMIT = "2d5d3b2f3cd3711028ad75b12788c13b25559ec6"
BASE = f"https://huggingface.co/datasets/{REPO}/resolve/{COMMIT}"
TREE = f"https://huggingface.co/api/datasets/{REPO}/tree/{COMMIT}/raw_meshes?limit=1000"
PERMISSIVE = {
    "Creative Commons - Attribution - Share Alike",
    "Creative Commons - Attribution",
    "Creative Commons - Public Domain Dedication",
    "Public Domain",
    "BSD License",
}
MIN_FACETS = 1000
MAX_FILE_BYTES = 3_000_000


def curl(args):
    return subprocess.run(["curl", "-sfL", "--retry", "5", "--max-time", "120", *args],
                          check=True, capture_output=True).stdout


def main():
    work, out = sys.argv[1], sys.argv[2]
    os.makedirs(work, exist_ok=True)
    for name in ("input_summary.csv", "contextual_data.csv"):
        p = os.path.join(work, name)
        if not os.path.exists(p):
            open(p, "wb").write(curl([f"{BASE}/metadata/{name}"]))
    tree = {}
    url = TREE
    while url:
        hdr_path = os.path.join(work, "tree.hdr")
        body = curl(["-D", hdr_path, url])
        for x in json.loads(body):
            tree[x["path"].split("/", 1)[1]] = x
        m = re.search(r'<([^>]+)>;\s*rel="next"', open(hdr_path).read())
        url = m.group(1) if m else None
    print(f"tree entries={len(tree)}", file=sys.stderr)

    rows = list(csv.DictReader(open(os.path.join(work, "input_summary.csv"), newline="")))
    ctx = {r["Thing ID"]: r for r in csv.DictReader(open(os.path.join(work, "contextual_data.csv"), newline=""))}
    by_thing = defaultdict(list)
    for r in rows:
        lic = r["License"]
        c = ctx.get(r["Thing ID"])
        if lic not in PERMISSIVE or c is None or c["License"] != lic:
            continue
        key = r["ID"] + ".stl"
        e = tree.get(key)
        if e is None or "lfs" not in e:
            continue
        size = e["size"]
        if (size - 84) % 50 or size > MAX_FILE_BYTES:
            continue
        n = (size - 84) // 50
        if n < MIN_FACETS:
            continue
        author = re.sub(r"[\t\r\n]", " ", c["Author"]).strip()
        by_thing[int(r["Thing ID"])].append(
            (int(r["ID"]), size, n, lic, author, e["lfs"]["oid"]))

    seen = set()
    picks = []
    probes = rejected = 0
    for thing in sorted(by_thing):
        for fid, size, n, lic, author, sha in sorted(by_thing[thing]):
            if sha in seen:
                continue
            probes += 1
            hdr = curl(["-r", "0-83", f"{BASE}/raw_meshes/{fid}.stl"])
            if len(hdr) != 84 or struct.unpack_from("<I", hdr, 80)[0] != n:
                rejected += 1
                continue
            seen.add(sha)
            picks.append((fid, thing, lic, author, size, n, sha))
            break
    with open(out, "w") as f:
        f.write("file_id\tthing_id\tlicense\tauthor\tsize_bytes\tn_facets\tsha256\n")
        for p in sorted(picks):
            f.write("\t".join(str(v) for v in p) + "\n")
    print(f"things={len(by_thing)} probes={probes} header_rejects={rejected} "
          f"picked={len(picks)} bytes={sum(p[4] for p in picks)}", file=sys.stderr)


if __name__ == "__main__":
    main()
