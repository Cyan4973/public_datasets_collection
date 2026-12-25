#!/usr/bin/env python3
"""Resolve sources.tsv from an ENCODE portal search JSON (see discover.sh).

Selection rule (deterministic, no value-based choice):
  1. keep records that are released GRCh38 DNase-seq 'peaks' bed narrowPeak
     files of the ENCODE Processing Pipeline flagged preferred_default=true,
     whose analysis step is the ENCODE4 hotspot2 step
     dnase-peak-calling-step-v-1-0 and whose single analysis is titled
     'ENCODE4 v3.0.0... GRCh38'.  The ENCODE3 dnase-call-hotspots-{se,pe}-step-v-2-1
     files (raw integer counts in column 7) are a different regime and dropped;
  2. require exactly one such file per experiment (asserted);
  3. sort by file accession and keep every 8th file starting with the first
     (index 0, 8, 16, ...).  The full population (1,458 files) would give about
     1.2 GB of float64 output, above the 1 GB primary cap.
"""
import argparse
import json
import re
import sys

STEP = "dnase-peak-calling-step-v-1-0"
STRIDE = 8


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
                r.get("preferred_default")) != (
                "released", "GRCh38", "bed", "narrowPeak", "peaks", "DNase-seq",
                "ENCODE Processing Pipeline", True):
            continue
        if (r.get("analysis_step_version") or {}).get("name") != STEP:
            continue
        titles = [x.get("title", "") for x in r.get("analyses", [])]
        if len(titles) != 1 or not re.fullmatch(r"ENCODE4 v3\.0\.0(-alpha\.[0-9]+)? GRCh38", titles[0]):
            raise SystemExit(f"unexpected analysis titles {titles} for {r['accession']}")
        keep.append(r)
    exps = [r["dataset"] for r in keep]
    if len(set(exps)) != len(exps):
        raise SystemExit("more than one preferred-default v-1-0 peaks file for some experiment")
    keep.sort(key=lambda r: r["accession"])
    sel = keep[::STRIDE]
    print(f"search records={len(graph)} v1_0_preferred={len(keep)} bytes_all={sum(r['file_size'] for r in keep)} "
          f"selected={len(sel)} bytes={sum(r['file_size'] for r in sel)}", file=sys.stderr)

    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("accession\texperiment\tbiosample_term_name\tbiosample_classification\tanalysis\tfile_size\tmd5sum\n")
        for r in sel:
            exp = r["dataset"].strip("/").split("/")[-1]
            term = r["biosample_ontology"]["term_name"].replace("\t", " ")
            fh.write("\t".join([r["accession"], exp, term, r["biosample_ontology"]["classification"],
                                r["analyses"][0]["title"], str(r["file_size"]), r["md5sum"]]) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
