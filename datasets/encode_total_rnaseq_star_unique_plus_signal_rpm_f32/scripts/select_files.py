#!/usr/bin/env python3
"""Deterministic file selection from an ENCODE search JSON (run by discover.sh).

Rules (all fixed, no randomness):
 1. Input = ENCODE search for released GRCh38 "total RNA-seq" bigWig files with
    output_type "plus strand signal of unique reads" produced by lab
    /labs/encode-processing-pipeline/.
 2. Keep one pipeline generation: analysis step version
    bulk-rna-seq-star-signal-generation-step-v-1-0 (ENCODE4 bulk RNA-seq
    pipeline v1.1.0-v1.2.4, STAR --outWigNorm RPM + bedGraphToBigWig).
    The older ENCODE3 GRCh38 V24 tracks (lrna-pe/se-star-signal-step) are
    dropped.  Every file must carry exactly one biological replicate.
 3. One file per experiment: lowest biological replicate, then lowest
    technical-replicate label, then lowest file accession.
 4. One experiment per biosample term name (lowest experiment accession), so
    the selection spans distinct biosamples rather than many K562 repeats.
 5. Order the per-biosample representatives by (file_size, accession) and take
    N at evenly spaced ranks, idx_i = round(i * (M - 1) / (N - 1)).  With
    --count 0 (the frozen choice) every representative is kept.
"""
from __future__ import annotations

import argparse
import json
import sys

STEP = "/analysis-step-versions/bulk-rna-seq-star-signal-generation-step-v-1-0/"
OUTPUT_TYPE = "plus strand signal of unique reads"
ASSAY = "total RNA-seq"
LAB = "/labs/encode-processing-pipeline/"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("search_json")
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    graph = json.load(open(args.search_json))["@graph"]
    n_all = len(graph)
    cand = []
    for f in graph:
        if f.get("status") != "released" or f.get("assembly") != "GRCh38":
            raise SystemExit(f"unexpected record outside query scope: {f['accession']}")
        if (f.get("output_type") != OUTPUT_TYPE or f.get("file_format") != "bigWig"
                or f.get("assay_title") != ASSAY):
            raise SystemExit(f"unexpected output type/format: {f['accession']}")
        lab = f.get("lab")
        lab = lab.get("@id") if isinstance(lab, dict) else lab
        if lab != LAB:
            raise SystemExit(f"unexpected lab {lab}: {f['accession']}")
        step = f.get("analysis_step_version")
        step = step.get("@id") if isinstance(step, dict) else step
        if step != STEP:
            continue
        if len(f.get("biological_replicates", [])) != 1:
            raise SystemExit(f"pooled/unreplicated track in scope: {f['accession']}")
        url = (f.get("cloud_metadata") or {}).get("url", "")
        if not url.startswith("https://encode-public.s3.amazonaws.com/") or not url.endswith(f"/{f['accession']}.bigWig"):
            raise SystemExit(f"unexpected cloud url for {f['accession']}: {url}")
        cand.append(f)

    per_exp: dict[str, dict] = {}
    for f in sorted(cand, key=lambda f: (f["biological_replicates"][0],
                                         sorted(f.get("technical_replicates", [])), f["accession"])):
        per_exp.setdefault(f["dataset"], f)

    per_term: dict[str, dict] = {}
    for exp in sorted(per_exp):
        f = per_exp[exp]
        per_term.setdefault(f["biosample_ontology"]["term_name"], f)

    reps = sorted(per_term.values(), key=lambda f: (f["file_size"], f["accession"]))
    m = len(reps)
    n = args.count or m
    if n > m or n < 2:
        raise SystemExit(f"cannot take {n} of {m}")
    picks = sorted({round(i * (m - 1) / (n - 1)) for i in range(n)})
    if len(picks) != n:
        raise SystemExit("rank collision in selection")
    chosen = [reps[i] for i in picks]

    with open(args.out, "w") as out:
        out.write("accession\texperiment\tbiosample_term_name\tbiosample_classification\t"
                  "biological_replicate\tanalysis\tfile_size\tmd5sum\turl\n")
        for f in sorted(chosen, key=lambda f: f["accession"]):
            exp = f["dataset"].strip("/").split("/")[-1]
            ana = ";".join(a.get("title", a.get("@id", "")) if isinstance(a, dict) else a
                           for a in f.get("analyses", []))
            out.write("\t".join([
                f["accession"], exp, f["biosample_ontology"]["term_name"],
                f["biosample_ontology"]["classification"], str(f["biological_replicates"][0]),
                ana, str(f["file_size"]), f["md5sum"], f["cloud_metadata"]["url"],
            ]) + "\n")
    tot = sum(f["file_size"] for f in chosen)
    print(f"search_records={n_all} per_replicate={len(cand)} experiments={len(per_exp)} "
          f"biosample_terms={m} selected={n} selected_file_bytes={tot}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
