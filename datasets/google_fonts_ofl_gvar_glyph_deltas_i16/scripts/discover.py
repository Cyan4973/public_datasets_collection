#!/usr/bin/env python3
"""Documentation of how scripts/fonts.tsv was resolved (author phase, 2026-12-16).

Not run by download/build/verify. Reproduce with:

  git ls-remote https://github.com/google/fonts.git refs/heads/main
      -> 214da10a99e5a6d390cb7465c4bd217f4d3f41ce
  git clone --depth 1 --filter=blob:none --no-checkout https://github.com/google/fonts.git /tmp/gf
  git -C /tmp/gf ls-tree -r HEAD ofl > /tmp/tree_ofl.txt         # metadata only, ~1 MB
  python3 discover.py /tmp/tree_ofl.txt > fonts.tsv

(The GitHub REST API was rate-limited for anonymous use during scouting, so the
blobless shallow clone replaces the recursive git-tree API call; it yields the
same paths and git blob SHA-1s.)

Selection rules:
  1. ofl/<family>/<Name>[<axes>].ttf, i.e. variable fonts under the SIL OFL tree;
  2. upright only: file name without "Italic" (every family has exactly one); 546 candidates;
  3. exclude ofl/playwrite* (52 upright near-duplicate handwriting families);
  4. two HTTP range requests per font (first 2 KiB: sfnt table directory;
     then 54 bytes of 'head') -> TrueType flavour, glyf+gvar present,
     unitsPerEm == 1000 (472 of 598 upright variable fonts are UPM 1000;
     2000/2048/1024/... are excluded because UPM rescales delta magnitudes);
  5. file size <= 4,000,000 bytes (Content-Range total). This drops 20 large
     files (~330 MB): the pan-CJK ideograph sets Chiron*/Noto Sans|Serif
     SC/TC/HK/JP/KR, 42dot Sans / Asta Sans, M PLUS 1/2/U, Google Sans,
     Datatype. They would dominate the byte budget with a handful of records
     that largely share glyph designs.
Result: 399 fonts, 152,702,560 bytes, each with its family OFL.txt blob SHA-1.
Near-duplicate families that survive these rules (e.g. Lexend spacing
variants, *SC small-caps twins) are removed content-wise at build time.
"""
import json
import re
import struct
import subprocess
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

COMMIT = "214da10a99e5a6d390cb7465c4bd217f4d3f41ce"
MAX_SIZE = 4_000_000


def rng(url: str, a: int, b: int):
    p = subprocess.run(["curl", "-sS", "-f", "-L", "--max-time", "60", "-r", f"{a}-{b}", "-D", "-", url],
                       capture_output=True, check=True)
    raw, total = p.stdout, None
    while raw.startswith(b"HTTP/"):
        i = raw.index(b"\r\n\r\n")
        hdr = raw[:i].decode("latin1")
        raw = raw[i + 4:]
        m = re.search(r"content-range: bytes \d+-\d+/(\d+)", hdr, re.I)
        if m:
            total = int(m.group(1))
    return raw, total


def probe(path: str) -> dict:
    url = f"https://raw.githubusercontent.com/google/fonts/{COMMIT}/" + urllib.parse.quote(path)
    d, total = rng(url, 0, 2047)
    n = struct.unpack(">H", d[4:6])[0]
    tabs = {}
    for i in range(n):
        tag, _cs, off, ln = struct.unpack(">4sIII", d[12 + 16 * i:28 + 16 * i])
        tabs[tag.decode("latin1")] = (off, ln)
    off = tabs["head"][0]
    h, _ = rng(url, off, off + 53)
    return dict(path=path, size=total, upm=struct.unpack(">H", h[18:20])[0], flavor=d[:4].hex(), tables=sorted(tabs))


def main() -> None:
    tree = {}
    for line in open(sys.argv[1], encoding="utf-8"):
        meta, path = line.rstrip("\n").split("\t")
        tree[path] = meta.split()[2]
    cands = sorted(p for p in tree if re.fullmatch(r"ofl/[^/]+/[^/]+\[[^/]*\]\.ttf", p)
                   and "Italic" not in p.rsplit("/", 1)[1] and not p.startswith("ofl/playwrite"))
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(probe, cands))
    print("path\tlocal_name\tsize_bytes\tgit_blob_sha1\tunits_per_em\tofl_git_blob_sha1")
    for x in res:
        if x["flavor"] != "00010000" or "gvar" not in x["tables"] or "glyf" not in x["tables"]:
            continue
        if x["upm"] != 1000 or x["size"] > MAX_SIZE:
            continue
        fam = x["path"].split("/")[1]
        base = x["path"].rsplit("/", 1)[1]
        local = fam + "__" + base.replace("[", "_").replace("]", "_").replace(",", "-")
        ofl = tree[x["path"].rsplit("/", 1)[0] + "/OFL.txt"]
        print(f"{x['path']}\t{local}\t{x['size']}\t{tree[x['path']]}\t{x['upm']}\t{ofl}")
    json.dump(res, sys.stderr)


if __name__ == "__main__":
    main()
