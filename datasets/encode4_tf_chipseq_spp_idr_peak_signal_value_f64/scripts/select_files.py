#!/usr/bin/env python3
"""Resolve sources.tsv from an ENCODE portal search JSON (see discover.sh).

Selection rule (deterministic, no value-based choice):
  1. keep records that are released GRCh38 TF ChIP-seq 'IDR thresholded peaks'
     bed narrowPeak files of the ENCODE Processing Pipeline flagged
     preferred_default, with exactly one analysis whose title starts with
     'ENCODE4 ' and analysis step
     tf-chip-seq-pooled-pseudoreplicated-idr-step-v-1-0 (IDR on the two
     pseudoreplicates with the pooled SPP peaks as the oracle list).
     The tf-chip-seq-pseudoreplicated-idr-step-v-1-0 files (432 unreplicated
     experiments) and every ENCODE3 optimal/conservative IDR file are dropped;
  2. sort by file accession and keep every 3rd file (indices 0, 3, 6, ...);
  3. the selected files must belong to distinct experiments.
Files with fewer than 1,000 peaks are NOT removed here (the portal does not
expose peak counts); build_samples.py excludes them and records the list.
"""
import argparse
import json
import sys

STEP = "tf-chip-seq-pooled-pseudoreplicated-idr-step-v-1-0"
STRIDE = 3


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
                "released", "GRCh38", "bed", "narrowPeak", "IDR thresholded peaks", "TF ChIP-seq",
                "ENCODE Processing Pipeline", True):
            continue
        if (r.get("analysis_step_version") or {}).get("name") != STEP:
            continue
        titles = [x.get("title", "") for x in r.get("analyses", [])]
        if len(titles) != 1 or not titles[0].startswith("ENCODE4 ") or not titles[0].endswith(" GRCh38"):
            continue
        keep.append(r)
    keep.sort(key=lambda r: r["accession"])
    sel = keep[::STRIDE]
    print(f"search records={len(graph)} pooled_pseudorep_idr={len(keep)} "
          f"experiments={len({r['dataset'] for r in keep})} selected={len(sel)} "
          f"bytes={sum(r['file_size'] for r in sel)}", file=sys.stderr)
    if len({r["dataset"] for r in sel}) != len(sel):
        raise SystemExit("FATAL: selected files are not from distinct experiments")

    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("accession\texperiment\ttarget\tbiosample_term_name\tbiosample_classification\t"
                 "biological_replicates\tanalysis\tdate_created\tfile_size\tmd5sum\n")
        for r in sel:
            exp = r["dataset"].strip("/").split("/")[-1]
            brep = ",".join(str(b) for b in r.get("biological_replicates", []))
            term = r["biosample_ontology"]["term_name"].replace("\t", " ")
            fh.write("\t".join([r["accession"], exp, (r.get("target") or {}).get("label", "").replace("\t", " "),
                                term, r["biosample_ontology"]["classification"], brep,
                                r["analyses"][0]["title"], r["date_created"][:10], str(r["file_size"]),
                                r["md5sum"]]) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
