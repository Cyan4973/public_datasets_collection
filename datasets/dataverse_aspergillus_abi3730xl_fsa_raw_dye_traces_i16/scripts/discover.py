#!/usr/bin/env python3
"""Resolve sources.tsv from the pinned Harvard Dataverse version-1.0 JSON.

Usage: discover.py <version_1.0.json> <out sources.tsv>

Keeps every .fsa data file of doi:10.7910/DVN/CXX0TG version 1.0, sorted by
filename (byte order), with its datafile id, size and MD5 as published by
Dataverse. The single Readme.tab (file-naming notes, copied into README.md)
is not a primary resource and is not listed.
"""
import json
import sys


def main() -> int:
    src, out = sys.argv[1], sys.argv[2]
    data = json.load(open(src, encoding="utf-8"))["data"]
    if (data.get("versionNumber"), data.get("versionMinorNumber"), data.get("versionState")) != (1, 0, "RELEASED"):
        raise SystemExit("unexpected dataset version")
    if data.get("license", {}).get("rightsIdentifier") != "CC0-1.0":
        raise SystemExit("unexpected license")
    rows = []
    for f in data["files"]:
        df = f["dataFile"]
        name = df["filename"]
        if not name.endswith(".fsa"):
            continue
        if f.get("restricted") or "/" in name or "\t" in name or name.startswith("."):
            raise SystemExit(f"unexpected file entry {name!r}")
        if df.get("checksum", {}).get("type") != "MD5":
            raise SystemExit(f"no MD5 for {name}")
        rows.append((name, int(df["id"]), int(df["filesize"]), df["checksum"]["value"]))
    rows.sort(key=lambda r: r[0].encode())
    if len({r[0].lower() for r in rows}) != len(rows):
        raise SystemExit("case-insensitive filename collision")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("filename\tdatafile_id\tsize_bytes\tmd5\n")
        for r in rows:
            fh.write(f"{r[0]}\t{r[1]}\t{r[2]}\t{r[3]}\n")
    print(f"files={len(rows)} bytes={sum(r[2] for r in rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
