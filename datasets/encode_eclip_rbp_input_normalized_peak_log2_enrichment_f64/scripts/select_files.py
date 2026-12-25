#!/usr/bin/env python3
"""Resolve sources.tsv from an ENCODE portal search JSON (see discover.sh).

Selection rule (deterministic, no value-based choice):
  1. keep released GRCh38 eCLIP 'peaks' files in bed narrowPeak format from the
     'Gene Yeo, UCSD' lab produced by the ENCODE3 input-normalization step
     eclip-normalization-step-v-1-0 (Perl implementation: %.15g prints, rows
     sorted by -log10 p descending within each (chrom, strand) block).  The
     encode4-eclip-normalization-step-v-1-0 files (Python reimplementation,
     17-digit reprs, coordinate-sorted rows) are a different stored-order
     regime and are excluded;
  2. keep only per-biological-replicate files (biological_replicates == [1] or
     [2]); the [1,2] merged/IDR files are a thresholded subset of the same
     peaks and are dropped;
  3. keep only the K562 and HepG2 cell lines (the 2 adrenal-gland tissue
     experiments are dropped: different biosample type, donor tissue);
  4. require exactly two files (replicate 1 and 2) per experiment;
  5. sort by (experiment accession, biological replicate).
"""
import argparse
import collections
import json
import sys

STEPS = {"eclip-normalization-step-v-1-0"}
CELL_LINES = {"K562", "HepG2"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("search_json")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    graph = json.load(open(a.search_json, encoding="utf-8"))["@graph"]
    keep = []
    for r in graph:
        if (r.get("status"), r.get("assembly"), r.get("file_format"), r.get("file_format_type"),
                r.get("output_type"), (r.get("lab") or {}).get("title")) != (
                "released", "GRCh38", "bed", "narrowPeak", "peaks", "Gene Yeo, UCSD"):
            continue
        if (r.get("analysis_step_version") or {}).get("name") not in STEPS:
            continue
        if r.get("biological_replicates") not in ([1], [2]):
            continue
        if (r.get("biosample_ontology") or {}).get("term_name") not in CELL_LINES:
            continue
        url = (r.get("cloud_metadata") or {}).get("url", "")
        if not url.startswith("https://encode-public.s3.amazonaws.com/") or not url.endswith("/" + r["accession"] + ".bed.gz"):
            raise SystemExit(f"unexpected url for {r['accession']}: {url}")
        keep.append(r)
    per_exp = collections.Counter(r["dataset"] for r in keep)
    bad = [e for e, n in per_exp.items() if n != 2]
    if bad:
        raise SystemExit(f"experiments without exactly 2 replicate files: {bad}")
    keep.sort(key=lambda r: (r["dataset"], r["biological_replicates"][0], r["accession"]))
    print(f"search records={len(graph)} selected={len(keep)} experiments={len(per_exp)} "
          f"bytes={sum(r['file_size'] for r in keep)}", file=sys.stderr)

    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("accession\texperiment\ttarget\tbiosample_term_name\tbiological_replicate\t"
                 "analysis_step\tfile_size\tmd5sum\turl\n")
        for r in keep:
            exp = r["dataset"].strip("/").split("/")[-1]
            fh.write("\t".join([r["accession"], exp, (r.get("target") or {}).get("label", "").replace("\t", " "),
                                r["biosample_ontology"]["term_name"], str(r["biological_replicates"][0]),
                                r["analysis_step_version"]["name"], str(r["file_size"]), r["md5sum"],
                                r["cloud_metadata"]["url"]]) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
