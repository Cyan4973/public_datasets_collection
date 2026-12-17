#!/usr/bin/env python3
"""Freeze sources.tsv from the ENCODE portal search JSON (used by discover.sh).

Usage: select_files.py SEARCH_JSON HEADS_DIR OUT_TSV

Every object of the search is re-checked field by field; HEADS_DIR holds one
`<accession>.hdr` file per object (curl -I of cloud_metadata.url) from which
the S3 ETag is pinned.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

EXPECT = {
    "file_format": "bam",
    "output_type": "alignments",
    "assay_title": "total RNA-seq",
    "assembly": "GRCh38",
    "status": "released",
    "mapped_run_type": "paired-ended",
    "mapped_read_length": 101,
    "genome_annotation": "V29",
}


def main() -> None:
    search, heads, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    graph = json.loads(search.read_text())["@graph"]
    rows = []
    dropped = []
    for f in graph:
        acc = f["accession"]
        why = [k for k, v in EXPECT.items() if f.get(k) != v]
        if f.get("lab", {}).get("title") != "ENCODE Processing Pipeline":
            why.append("lab")
        if f.get("biosample_ontology", {}).get("classification") != "cell line":
            why.append("classification")
        sw = {s["software"]["name"]: s["version"] for s in f.get("analysis_step_version", {}).get("software_versions", [])}
        if sw.get("star") != "2.5.1b":
            why.append("star_version")
        sub = f.get("submitted_file_name") or ""
        if not sub.endswith("_genome.bam"):
            why.append("not_genome_bam")
        cm = f.get("cloud_metadata") or {}
        url = cm.get("url", "")
        if not re.fullmatch(r"https://encode-public\.s3\.amazonaws\.com/\d{4}/\d{2}/\d{2}/[0-9a-f-]{36}/" + acc + r"\.bam", url):
            why.append("url")
        if cm.get("file_size") != f.get("file_size"):
            why.append("size")
        hdr = (heads / f"{acc}.hdr").read_text(errors="replace") if (heads / f"{acc}.hdr").exists() else ""
        etag = ""
        length = None
        for ln in hdr.replace("\r", "").splitlines():
            if ln.lower().startswith("etag:"):
                etag = ln.split(":", 1)[1].strip().strip('"')
            if ln.lower().startswith("content-length:"):
                length = int(ln.split(":", 1)[1])
        if not etag or length != f.get("file_size"):
            why.append("head")
        if why:
            dropped.append((acc, why))
            continue
        rows.append([
            acc,
            f["dataset"].strip("/").split("/")[-1],
            f["biosample_ontology"]["term_name"].replace("\t", " "),
            ",".join(map(str, f.get("biological_replicates", []))),
            ",".join(f.get("technical_replicates", [])),
            str(f["file_size"]),
            f["md5sum"],
            etag,
            url,
        ])
    rows.sort(key=lambda r: r[0])
    with out.open("w") as fh:
        fh.write("accession\texperiment\tbiosample_term_name\tbiological_replicates\ttechnical_replicates\tfile_size\tmd5sum\ts3_etag\turl\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    print(f"search_objects={len(graph)} selected={len(rows)} dropped={len(dropped)}")
    for acc, why in dropped:
        print(f"dropped {acc}: {','.join(why)}")


if __name__ == "__main__":
    main()
