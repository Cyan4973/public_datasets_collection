#!/usr/bin/env python3
"""Resolve sources.tsv from an ENCODE portal search JSON (see discover.sh).

Selection rule (deterministic, no value-based choice):
  1. keep records that are released GRCh38 H3K4me3 Histone ChIP-seq
     'pseudoreplicated peaks' bed narrowPeak files of the ENCODE Processing
     Pipeline flagged preferred_default, whose single analysis is an ENCODE4
     analysis ('ENCODE4 vX.Y.Z GRCh38') and whose analysis step is one of the
     two ENCODE4 MACS2 pseudoreplicate-overlap steps
     (histone-chip-seq-pseudoreplicated-overlap-step-v-1-0 for unreplicated,
      histone-chip-seq-pooled-pseudoreplicated-overlap-step-v-1-0 for
      replicated experiments).
     ENCODE3-pipeline files (histone-unreplicated-partition-concordance-*,
     older MACS2 / older pipeline) are dropped so the family is one pipeline
     generation; every experiment that has an ENCODE3 file also has an
     ENCODE4 one;
  2. one file per experiment: the largest biological_replicates set first,
     then the lowest file accession (with step 1 this is already unique);
  3. rows sorted by experiment accession.
"""
import argparse
import json
import re
import sys

STEPS = {
    "histone-chip-seq-pseudoreplicated-overlap-step-v-1-0",
    "histone-chip-seq-pooled-pseudoreplicated-overlap-step-v-1-0",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("search_json")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    graph = json.load(open(a.search_json, encoding="utf-8"))["@graph"]
    keep = []
    for r in graph:
        if (r.get("status"), r.get("assembly"), r.get("file_format"), r.get("file_format_type"),
                r.get("output_type"), r.get("assay_title"), (r.get("lab") or {}).get("title"),
                (r.get("target") or {}).get("label"), r.get("preferred_default")) != (
                "released", "GRCh38", "bed", "narrowPeak", "pseudoreplicated peaks", "Histone ChIP-seq",
                "ENCODE Processing Pipeline", "H3K4me3", True):
            continue
        if (r.get("analysis_step_version") or {}).get("name") not in STEPS:
            continue
        titles = [x.get("title", "") for x in r.get("analyses", [])]
        if len(titles) != 1 or not re.fullmatch(r"ENCODE4 v[0-9.]+ GRCh38", titles[0]):
            continue
        url = (r.get("cloud_metadata") or {}).get("url", "")
        if not url.startswith("https://encode-public.s3.amazonaws.com/") or not url.endswith("/" + r["accession"] + ".bed.gz"):
            continue
        keep.append(r)
    print(f"search records={len(graph)} encode4_overlap={len(keep)}", file=sys.stderr)

    per_exp = {}
    for r in sorted(keep, key=lambda r: (-len(r.get("biological_replicates", [])), r["accession"])):
        per_exp.setdefault(r["dataset"], r)
    sel = sorted(per_exp.values(), key=lambda r: r["dataset"])
    print(f"experiments={len(per_exp)} selected={len(sel)} bytes={sum(r['file_size'] for r in sel)}", file=sys.stderr)

    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("accession\texperiment\tbiosample_term_name\tbiosample_classification\t"
                 "biological_replicates\tanalysis\tfile_size\tmd5sum\turl\n")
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
