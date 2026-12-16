#!/usr/bin/env python3
"""Resolve the pinned raw_counts selection (sources.tsv) from the NCBI GEO FTP.

Metadata requests only (directory listings, HEAD, and one 64 KiB range GET per
selected file to read its header line). Network I/O goes through curl.

Selection rule (deterministic, documented in README.md):
  1. Take every GSE<k>nnn/ directory of https://ftp.ncbi.nlm.nih.gov/geo/rnaseq_counts/
     in ascending numeric order of <k>.
  2. In each directory, list the files named GSE<n>_raw_counts_GRCh38.p13_NCBI.tsv.gz
     (never norm_counts_FPKM / norm_counts_TPM) in ascending numeric order of <n>.
  3. Keep the first file whose listed (rounded) size lies in [LO, HI] and whose
     exact HEAD Content-Length also lies in [LO, HI]. One file per directory.
  4. Read the header (GeneID + GSM ids) from a 64 KiB range GET and record the
     number of GSM columns. GSM columns are capped at build time (first 50 in
     header order), and GSMs already taken from an earlier file are skipped.

Usage: discover.py --out sources.tsv [--lo 200000 --hi 800000]
"""
import argparse
import re
import subprocess
import sys
import zlib

BASE = "https://ftp.ncbi.nlm.nih.gov/geo/rnaseq_counts/"
UA = "openzl-public-datasets-geo-rnaseq-discover/1.0"
FILE_RE = re.compile(
    r'<a href="(GSE(\d+)_raw_counts_GRCh38\.p13_NCBI\.tsv\.gz)">[^<]*</a>\s+(\S+ \S+)\s+(\S+)')
DIR_RE = re.compile(r'href="GSE(\d+)nnn/"')


def curl(args):
    cmd = ["curl", "--globoff", "--fail", "--silent", "--show-error", "--location",
           "--max-time", "120", "--retry", "5", "--retry-delay", "5", "--user-agent", UA] + args
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def listed_size(tok):
    mult = {"K": 1e3, "M": 1e6, "G": 1e9}
    return float(tok[:-1]) * mult[tok[-1]] if tok[-1] in mult else float(tok)


def head(url):
    out = curl(["--head", url]).decode("latin-1")
    size = mod = None
    for line in out.splitlines():
        k, _, v = line.partition(":")
        if k.lower() == "content-length":
            size = int(v.strip())
        elif k.lower() == "last-modified":
            mod = v.strip()
    return size, mod


def header_gsms(url):
    blob = curl(["--range", "0-65535", url])
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    text = d.decompress(blob).decode("ascii")
    first = text.split("\n", 1)[0].split("\t")
    if first[0] != "GeneID" or not all(re.fullmatch(r"GSM\d+", g) for g in first[1:]):
        raise ValueError(f"bad header in {url}: {first[:4]}")
    return first[1:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--lo", type=int, default=200000)
    ap.add_argument("--hi", type=int, default=800000)
    a = ap.parse_args()
    root = curl([BASE]).decode("latin-1")
    dirs = sorted({int(k) for k in DIR_RE.findall(root)})
    print(f"directories={len(dirs)}", file=sys.stderr)
    rows = []
    for k in dirs:
        d = f"GSE{k}nnn"
        listing = curl([BASE + d + "/"]).decode("latin-1")
        files = sorted(((int(m.group(2)), m.group(1), listed_size(m.group(4)))
                        for m in FILE_RE.finditer(listing)))
        chosen = None
        for n, name, approx in files:
            if not (a.lo <= approx <= a.hi):
                continue
            url = BASE + d + "/" + name
            size, mod = head(url)
            if size is not None and a.lo <= size <= a.hi:
                chosen = (n, name, size, mod, url)
                break
        if chosen is None:
            print(f"{d}: no file in window (raw_counts files={len(files)})", file=sys.stderr)
            continue
        n, name, size, mod, url = chosen
        gsms = header_gsms(url)
        rows.append((f"GSE{n}", d, name, size, mod, len(gsms), gsms[0], gsms[-1], url))
        print(f"{d}: {name} size={size} gsm={len(gsms)} files_in_dir={len(files)}", file=sys.stderr)
    with open(a.out, "w") as fh:
        fh.write("gse\tdirectory\tfilename\tsize_bytes\tlast_modified\theader_gsm_count\t"
                 "first_gsm\tlast_gsm\tsha256\turl\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r[:8]) + "\t-\t" + r[8] + "\n")
    print(f"selected={len(rows)} bytes={sum(r[3] for r in rows)} "
          f"header_gsms={sum(r[5] for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
