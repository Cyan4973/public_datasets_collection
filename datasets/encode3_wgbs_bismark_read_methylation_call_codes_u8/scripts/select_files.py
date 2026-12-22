#!/usr/bin/env python3
"""Freeze sources.tsv from the ENCODE portal search JSON (used by discover.sh).

Usage: select_files.py SEARCH_JSON HEADS_DIR OUT_TSV

Keeps only ENCODE3 GRCh38 WGBS alignment BAMs produced by the single-end
Bismark v0.15.0 / Bowtie1 1.0.1 branch of the ENCODE DNA methylation pipeline
(dme-align-se 1.1, dna-me-pipeline 2.1.0, mott-trim.py 0.1); the paired-end
Bismark/Bowtie2 branch (dme-align-pe) is a different aligner and read layout
and is excluded. Then takes ONE BAM per experiment: the lexicographically
lowest ENCFF accession. HEADS_DIR holds
`<accession>.hdr` (curl -I of cloud_metadata.url) from which the S3 ETag is
pinned.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

EXPECT = {
    "file_format": "bam",
    "output_type": "alignments",
    "assay_title": "WGBS",
    "assembly": "GRCh38",
    "status": "released",
    "mapped_run_type": "single-ended",
}
SOFTWARE = {
    "bismark": "0.15.0",
    "bowtie": "1.0.1",
    "dme-align-se": "1.1",
    "dna-me-pipeline": "2.1.0",
    "mott-trim.py": "0.1",
}


def main() -> None:
    search, heads, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    graph = json.loads(search.read_text())["@graph"]
    cands = []
    dropped = []
    for f in graph:
        acc = f["accession"]
        why = [k for k, v in EXPECT.items() if f.get(k) != v]
        if f.get("lab", {}).get("title") != "ENCODE Processing Pipeline":
            why.append("lab")
        if f.get("award", {}).get("rfa") != "ENCODE3":
            why.append("award")
        rfas = {r for a in f.get("analyses", []) for r in a.get("pipeline_award_rfas", [])}
        if rfas != {"ENCODE3"}:
            why.append("pipeline_rfa")
        sw = {s["software"]["name"]: s["version"] for s in f.get("analysis_step_version", {}).get("software_versions", [])}
        for name, ver in SOFTWARE.items():
            if sw.get(name) != ver:
                why.append(f"sw:{name}")
        if "bowtie2" in sw:
            why.append("bowtie2_pe_branch")
        sub = f.get("submitted_file_name") or ""
        if not sub.endswith("_techrep.bam"):
            why.append("not_se_techrep_bam")
        cm = f.get("cloud_metadata") or {}
        url = cm.get("url", "")
        if not re.fullmatch(r"https://encode-public\.s3\.amazonaws\.com/\d{4}/\d{2}/\d{2}/[0-9a-f-]{36}/" + acc + r"\.bam", url):
            why.append("url")
        if cm.get("file_size") != f.get("file_size"):
            why.append("size")
        if why:
            dropped.append((acc, why))
            continue
        cands.append(f)
    best: dict[str, dict] = {}
    for f in sorted(cands, key=lambda f: f["accession"]):
        best.setdefault(f["dataset"], f)
    rows = []
    for f in best.values():
        acc = f["accession"]
        hp = heads / f"{acc}.hdr"
        hdr = hp.read_text(errors="replace") if hp.exists() else ""
        etag = ""
        length = None
        for ln in hdr.replace("\r", "").splitlines():
            if ln.lower().startswith("etag:"):
                etag = ln.split(":", 1)[1].strip().strip('"')
            if ln.lower().startswith("content-length:"):
                length = int(ln.split(":", 1)[1])
        if not etag or length != f["file_size"]:
            raise SystemExit(f"FATAL: HEAD of {acc} missing ETag or size mismatch ({length} vs {f['file_size']})")
        rows.append([
            acc,
            f["dataset"].strip("/").split("/")[-1],
            f["biosample_ontology"]["term_name"].replace("\t", " "),
            f["biosample_ontology"]["classification"].replace("\t", " "),
            str(f["mapped_read_length"]),
            str(f["file_size"]),
            f["md5sum"],
            etag,
            f["cloud_metadata"]["url"],
        ])
    rows.sort(key=lambda r: r[0])
    with out.open("w") as fh:
        fh.write("accession\texperiment\tbiosample_term_name\tbiosample_classification\tmapped_read_length\tfile_size\tmd5sum\ts3_etag\turl\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    print(f"search_objects={len(graph)} se_bismark_bt1={len(cands)} experiments={len(rows)} dropped={len(dropped)}")
    for acc, why in dropped:
        print(f"dropped {acc}: {','.join(why)}")


if __name__ == "__main__":
    main()
