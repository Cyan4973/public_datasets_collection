#!/usr/bin/env python3
"""Resolve the MSL DAN active-mode EDR products into sources.tsv.

paths   : print data/solNNNNN/<product> (lowercase, no extension) for every
          index.tab row whose PRODUCT_ID type code (chars 14-16) is EAC.
sources : join index.tab, the volume MD5 list and HEAD Content-Lengths into
          sources.tsv (sorted by SCLK start, then product id).
"""
import argparse
import csv
import re
import sys


def eac_rows(index_path):
    out = []
    with open(index_path, newline="", encoding="ascii") as fh:
        for row in csv.reader(fh):
            pid = row[8].strip()
            if pid[13:16] != "EAC":
                continue
            path = row[4].strip().rstrip("/").lower()
            m = re.fullmatch(r"data/sol(\d{5})", path)
            if not m:
                raise SystemExit(f"unexpected PATH_NAME {row[4]!r}")
            if not re.fullmatch(r"DN[AB]_\d{9}EAC\d{11}_______M1", pid):
                raise SystemExit(f"unexpected PRODUCT_ID {pid!r}")
            if row[7].strip() != "EDR":
                raise SystemExit(f"unexpected PRODUCT_TYPE {row[7]!r}")
            out.append({"sol": int(m.group(1)), "dir": path, "product": pid.lower(),
                        "sclk": int(pid[4:13]), "release": row[6].strip()})
    out.sort(key=lambda r: (r["sclk"], r["product"]))
    return out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("paths")
    p.add_argument("--index", required=True)
    s = sub.add_parser("sources")
    s.add_argument("--index", required=True)
    s.add_argument("--md5", required=True)
    s.add_argument("--heads", required=True)
    a = ap.parse_args()
    rows = eac_rows(a.index)
    if a.cmd == "paths":
        for r in rows:
            print(f"{r['dir']}/{r['product']}")
        return
    md5 = {}
    with open(a.md5, encoding="ascii") as fh:
        for line in fh:
            h, p = line.split(None, 1)
            md5[p.strip().replace("\\", "/").lower()] = h.lower()
    heads = {}
    with open(a.heads, encoding="ascii") as fh:
        for line in fh:
            k, v = line.rstrip("\n").split("\t")
            heads[k] = int(v)
    w = sys.stdout
    w.write("sol\trel_dir\tproduct\tdat_bytes\tdat_md5\tlbl_md5\n")
    for r in rows:
        key = f"{r['dir']}/{r['product']}"
        dm = md5[f"msldan_0xxx/{key}.dat"]
        lm = md5[f"msldan_0xxx/{key}.lbl"]
        w.write(f"{r['sol']}\t{r['dir']}\t{r['product']}\t{heads[key]}\t{dm}\t{lm}\n")


if __name__ == "__main__":
    main()
