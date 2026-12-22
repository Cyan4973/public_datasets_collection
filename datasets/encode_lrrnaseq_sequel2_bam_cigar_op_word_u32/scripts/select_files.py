#!/usr/bin/env python3
"""Freeze sources.tsv from ENCODE portal search JSON (used by discover.sh only).

Usage: select_files.py ALN_JSON RAW_JSON HEADS_DIR OUT_TSV

ALN_JSON: File search for long-read RNA-seq GRCh38 pipeline alignments BAMs.
RAW_JSON: File search for every released long-read RNA-seq raw-data file
          (reads / subreads / signal), used to find each experiment's platform.
HEADS_DIR: one <accession>.hdr per selected file (curl -I of the S3 URL), for
          the S3 ETag and Content-Length pins.

Selection:
  * alignments BAM, GRCh38, released, lab ENCODE Processing Pipeline,
    analysis step long-read-rna-seq-filtering-step-v-2-0 with exactly
    TranscriptClean 2.0.2 / TALON 5.0 / samtools 1.9 / R 3.3.2,
    submitted name *_labeled.bam, s3 URL present;
  * the experiment's raw-data files are ALL "Pacific Biosciences Sequel II"
    (experiments with any Sequel (I), ONT or platform-less raw file dropped);
  * one BAM per experiment: lowest biological replicate, then lowest accession.
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

SW_EXPECT = {"transcriptclean": "2.0.2", "talon": "5.0", "samtools": "1.9", "r": "3.3.2"}
STEP = "long-read-rna-seq-filtering-step-v-2-0"
PLATFORM = "Pacific Biosciences Sequel II"
URL_RE = re.compile(r"^https://encode-public\.s3\.amazonaws\.com/\d{4}/\d{2}/\d{2}/[0-9a-f-]{36}/(ENCFF[0-9A-Z]{6})\.bam$")


def main() -> None:
    aln = json.loads(Path(sys.argv[1]).read_text())["@graph"]
    raw = json.loads(Path(sys.argv[2]).read_text())["@graph"]
    heads = Path(sys.argv[3])
    out = Path(sys.argv[4])

    plat: dict[str, set] = defaultdict(set)
    for r in raw:
        plat[r["dataset"]].add((r.get("platform") or {}).get("term_name"))

    dropped: list[tuple[str, str]] = []
    byexp: dict[str, list] = defaultdict(list)
    for f in aln:
        acc = f["accession"]
        why = []
        if f.get("status") != "released":
            why.append("status")
        if f.get("assembly", "GRCh38") != "GRCh38":
            why.append("assembly")
        asv = f.get("analysis_step_version") or {}
        if asv.get("name") != STEP:
            why.append("step")
        sw = {s["software"]["name"]: s["version"] for s in asv.get("software_versions", [])}
        if sw != SW_EXPECT:
            why.append("software")
        if not (f.get("submitted_file_name") or "").endswith("_labeled.bam"):
            why.append("submitted_name")
        url = (f.get("cloud_metadata") or {}).get("url", "")
        m = URL_RE.match(url)
        if not m or m.group(1) != acc or f.get("no_file_available"):
            why.append("url")
        if plat.get(f["dataset"]) != {PLATFORM}:
            why.append("platform=" + "|".join(sorted(map(str, plat.get(f["dataset"], {"none"})))))
        if why:
            dropped.append((acc, ",".join(why)))
            continue
        byexp[f["dataset"]].append(f)

    rows = []
    for exp, fs in sorted(byexp.items()):
        fs.sort(key=lambda a: (min(a.get("biological_replicates") or [99]), a["accession"]))
        f = fs[0]
        acc = f["accession"]
        hdr = (heads / f"{acc}.hdr").read_text(errors="replace")
        etag = re.findall(r'(?im)^etag:\s*"([0-9a-f]{32}(?:-\d+)?)"', hdr)
        clen = re.findall(r"(?im)^content-length:\s*(\d+)", hdr)
        if not etag or not clen or int(clen[-1]) != f["file_size"]:
            raise SystemExit(f"FATAL: HEAD pins mismatch for {acc}")
        bo = f.get("biosample_ontology") or {}
        rows.append([
            acc, exp.strip("/").split("/")[-1], bo.get("term_name", ""), bo.get("classification", ""),
            ",".join(map(str, f.get("biological_replicates") or [])), str(f["file_size"]), f["md5sum"],
            etag[-1], f["cloud_metadata"]["url"], f.get("date_created", "")[:10], str(len(fs)),
        ])
    cols = ["accession", "experiment", "biosample_term_name", "biosample_classification",
            "biological_replicates", "file_size", "md5sum", "s3_etag", "url", "date_created",
            "experiment_bam_count"]
    with out.open("w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            fh.write("\t".join(x.replace("\t", " ") for x in r) + "\n")
    print(f"selected {len(rows)} BAMs (one per experiment) from {len(aln)} search objects; dropped {len(dropped)} objects")
    for acc, why in dropped:
        print(f"  drop {acc}: {why}")


if __name__ == "__main__":
    main()
