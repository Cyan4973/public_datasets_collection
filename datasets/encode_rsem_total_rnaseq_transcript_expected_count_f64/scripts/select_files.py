#!/usr/bin/env python3
"""Resolve sources.tsv from an ENCODE portal search JSON (see discover.sh).

Selection rule (deterministic, no value-based choice):
  1. keep records that are released GRCh38 / GENCODE V29 total RNA-seq
     'transcript quantifications' TSVs from the ENCODE Processing Pipeline
     whose analysis_step_version software is RSEM only
     (bulk-rna-seq-rsem-quantification-step-v-1-0); kallisto files share the
     output_type and are dropped;
  2. one file per experiment: the lowest RSEM file accession;
  3. one experiment per biosample term name: the lowest experiment accession;
  4. sort the per-term representatives by experiment accession and keep every
     STRIDE-th one starting at index 0 (STRIDE=3 -> 73 of 219 terms), which
     spreads the subset over the whole accession range instead of the oldest
     ENCSR000xxx block.
"""
import argparse
import json
import re
import sys

STEP = "bulk-rna-seq-rsem-quantification-step-v-1-0"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("search_json")
    ap.add_argument("--stride", type=int, default=3)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    graph = json.load(open(a.search_json, encoding="utf-8"))["@graph"]
    keep = []
    for r in graph:
        asv = r.get("analysis_step_version") or {}
        sw = sorted({s["software"]["title"] for s in asv.get("software_versions", [])})
        if sw != ["RSEM"] or asv.get("name") != STEP:
            continue
        if (r.get("status"), r.get("assembly"), r.get("genome_annotation"), r.get("file_format"),
                r.get("output_type"), r.get("assay_title"), (r.get("lab") or {}).get("title")) != (
                "released", "GRCh38", "V29", "tsv", "transcript quantifications", "total RNA-seq",
                "ENCODE Processing Pipeline"):
            continue
        titles = [x.get("title", "") for x in r.get("analyses", [])]
        if len(titles) != 1 or not re.fullmatch(r"ENCODE4 v[0-9.]+ GRCh38 V29", titles[0]):
            continue
        url = (r.get("cloud_metadata") or {}).get("url", "")
        if not url.startswith("https://encode-public.s3.amazonaws.com/") or not url.endswith("/" + r["accession"] + ".tsv"):
            continue
        keep.append(r)
    print(f"search records={len(graph)} rsem_v29={len(keep)}", file=sys.stderr)

    per_exp = {}
    for r in sorted(keep, key=lambda r: r["accession"]):
        per_exp.setdefault(r["dataset"], r)
    per_term = {}
    for exp in sorted(per_exp):
        r = per_exp[exp]
        per_term.setdefault(r["biosample_ontology"]["term_name"], r)
    reps = sorted(per_term.values(), key=lambda r: r["dataset"])
    sel = reps[:: a.stride]
    print(f"experiments={len(per_exp)} biosample_terms={len(per_term)} selected={len(sel)} "
          f"bytes={sum(r['file_size'] for r in sel)}", file=sys.stderr)

    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("accession\texperiment\tbiosample_term_name\tbiosample_classification\t"
                 "biological_replicate\tanalysis\tfile_size\tmd5sum\turl\n")
        for r in sel:
            exp = r["dataset"].strip("/").split("/")[-1]
            brep = ",".join(str(b) for b in r.get("biological_replicates", []))
            term = r["biosample_ontology"]["term_name"].replace("\t", " ")
            fh.write("\t".join([r["accession"], exp, term, r["biosample_ontology"]["classification"], brep,
                                r["analyses"][0]["title"], str(r["file_size"]), r["md5sum"],
                                r["cloud_metadata"]["url"]]) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
