#!/usr/bin/env python3
"""Documentation of how scripts/fonts.tsv was resolved (author phase, 2026-12-24).

Not run by download/build/verify. Reproduce (scratch directory, anonymous access):

  git init gf && cd gf && git remote add origin https://github.com/google/fonts.git
  git fetch --depth 1 --filter=blob:none origin ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9
  git ls-tree -r FETCH_HEAD > ../tree.txt       # paths + git blob SHA-1s, no blobs
  cd .. && python3 discover.py tree.txt cache.jsonl fonts.tsv rejected.tsv

(The anonymous GitHub REST git-tree API answered 403 "rate limit exceeded"
during authoring, and jsDelivr's listing API refuses the >50 MB package, so the
blobless shallow fetch replaces them. Do NOT run `git ls-tree -l`: sizes force a
lazy fetch of every blob.)

Selection:
  1. *.ttf under ofl/ or apache/ without '[' in the path (static fonts; variable
     fonts carry no hdmx). ufl/ (Ubuntu Font Licence) is excluded to keep the
     licences to OFL-1.1 / Apache-2.0; axisregistry/ and lang/ test files too.
  2. Excluded: apache/aclonica, apache/specialelite, apache/robotoslab (the files
     google_fonts_glyf_coordinates_i16 ingests).
  3. One HTTP range GET per font (bytes 0-4095; sfnt table directory and the
     Content-Range total size) -> keep fonts with an 'hdmx' table.
  4. For those, range GETs of the maxp and hdmx tables; strict parse (see
     hdmx.parse_hdmx). Fonts failing the strict parse go to rejected.tsv.
  5. The family licence file (ofl/<fam>/OFL.txt or apache/<fam>/LICENSE.txt)
     must exist in the tree; its blob SHA-1 is pinned.
Duplicate / near-duplicate hdmx tables are removed at build time (hdmx.derive).
"""
import json
import os
import re
import struct
import subprocess
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hdmx  # noqa: E402

RAW = f"https://raw.githubusercontent.com/google/fonts/{hdmx.COMMIT}/"
EXCLUDE_DIRS = ("apache/aclonica/", "apache/specialelite/", "apache/robotoslab/")
# Family directories whose OFL.txt is SIL OFL Version 1.0 rather than 1.1.
OFL_1_0_FAMILIES = ("ofl/jomolhari",)


def rng(url: str, a: int, b: int):
    for attempt in range(8):
        p = subprocess.run(["curl", "-sS", "-L", "--max-time", "60", "-r", f"{a}-{b}", "-D", "-", url],
                           capture_output=True)
        raw, total, status = p.stdout, None, None
        while raw.startswith(b"HTTP/"):
            i = raw.index(b"\r\n\r\n")
            hdr = raw[:i].decode("latin1")
            raw = raw[i + 4:]
            status = int(hdr.split()[1])
            m = re.search(r"content-range: bytes \d+-\d+/(\d+)", hdr, re.I)
            if m:
                total = int(m.group(1))
        if p.returncode == 0 and status == 206 and len(raw) == min(b, (total or b + 1) - 1) - a + 1:
            return raw, total
        time.sleep(min(60, 2 ** attempt))
    raise RuntimeError(f"range GET failed {url} {a}-{b} (status {status})")


def probe(path: str) -> dict:
    url = RAW + urllib.parse.quote(path)
    head, total = rng(url, 0, 4095)
    out = {"path": path, "size_bytes": total}
    try:
        tables = hdmx.read_table_directory(head)
    except hdmx.HdmxError as exc:
        out["error"] = f"directory: {exc}"
        return out
    out["has_hdmx"] = "hdmx" in tables
    if not out["has_hdmx"]:
        return out
    _, moff, mlen = tables["maxp"]
    hck, hoff, hlen = tables["hdmx"]
    maxp, _ = rng(url, moff, moff + min(mlen, 32) - 1)
    table, _ = rng(url, hoff, hoff + hlen - 1)
    out.update(hdmx_offset=hoff, hdmx_length=hlen, hdmx_checksum=hck)
    try:
        n = hdmx.maxp_num_glyphs(maxp)
        out["num_glyphs"] = n
        recs, _pad = hdmx.parse_hdmx(table, n)
        out.update(num_records=len(recs), value_count=len(recs) * n,
                   hdmx_sha256=hdmx.hashlib.sha256(table).hexdigest())
    except hdmx.HdmxError as exc:
        out["error"] = f"hdmx: {exc}"
    return out


def main() -> None:
    tree_txt, cache_path, fonts_tsv, rejected_tsv = sys.argv[1:5]
    tree = {}
    for line in open(tree_txt, encoding="utf-8"):
        meta, path = line.rstrip("\n").split("\t")
        tree[path] = meta.split()[2]
    cands = sorted(p for p in tree if p.endswith(".ttf") and "[" not in p
                   and p.split("/")[0] in ("ofl", "apache") and not p.startswith(EXCLUDE_DIRS))
    cache = {}
    if os.path.exists(cache_path):
        for line in open(cache_path, encoding="utf-8"):
            r = json.loads(line)
            cache[r["path"]] = r
    todo = [p for p in cands if p not in cache]
    print(f"{len(cands)} candidates, {len(todo)} to probe", file=sys.stderr)
    with open(cache_path, "a", encoding="utf-8") as fh, ThreadPoolExecutor(6) as ex:
        for i, r in enumerate(ex.map(probe, todo)):
            cache[r["path"]] = r
            fh.write(json.dumps(r) + "\n")
            fh.flush()
            if i % 200 == 0:
                print(f"  {i}/{len(todo)}", file=sys.stderr)
    rows, rejected = [], []
    for p in cands:
        r = cache[p]
        if not r.get("has_hdmx") and "error" not in r:
            continue
        if "error" in r:
            rejected.append((p, r["error"]))
            continue
        fam_dir = p.rsplit("/", 1)[0]
        lic_name, kind = ("OFL.txt", "OFL") if p.startswith("ofl/") else ("LICENSE.txt", "Apache-2.0")
        # ofl/jomolhari/OFL.txt is SIL OFL 1.0 (found after the first download run);
        # hdmx.license_ok checks that text exactly for license_kind=OFL-1.0.
        if fam_dir in OFL_1_0_FAMILIES:
            kind = "OFL-1.0"
        lic_path = f"{fam_dir}/{lic_name}"
        if lic_path not in tree:
            rejected.append((p, f"no {lic_name} in family directory"))
            continue
        fam = fam_dir.split("/")[1]
        rows.append([p, f"{fam}__{p.rsplit('/', 1)[1]}", r["size_bytes"], tree[p], lic_path,
                     f"{fam}__{lic_name}", tree[lic_path], kind, r["num_glyphs"], r["hdmx_offset"],
                     r["hdmx_length"], r["hdmx_checksum"], r["hdmx_sha256"], r["num_records"],
                     r["value_count"]])
    with open(fonts_tsv, "w", encoding="utf-8") as fh:
        fh.write("\t".join(hdmx.FONTS_TSV_FIELDS) + "\n")
        for row in rows:
            fh.write("\t".join(map(str, row)) + "\n")
    with open(rejected_tsv, "w", encoding="utf-8") as fh:
        fh.write("path\treason\n")
        for p, why in rejected:
            fh.write(f"{p}\t{why}\n")
    n_hdmx = sum(1 for p in cands if cache[p].get("has_hdmx"))
    print(f"probed {len(cands)}; with hdmx {n_hdmx}; pinned {len(rows)} "
          f"({sum(r[2] for r in rows)} font bytes, {sum(r[14] for r in rows)} values); "
          f"rejected {len(rejected)}", file=sys.stderr)


if __name__ == "__main__":
    main()
