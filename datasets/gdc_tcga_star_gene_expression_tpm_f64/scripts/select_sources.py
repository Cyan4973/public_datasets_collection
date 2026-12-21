#!/usr/bin/env python3
"""Deterministically select the pinned STAR - Counts file subset from GDC /files pages.

Input: one or more JSON pages returned by POST https://api.gdc.cancer.gov/files
(filter data_type = "Gene Expression Quantification" AND
analysis.workflow_type = "STAR - Counts" AND access = open AND
cases.project.program.name = TCGA).
Output: sources.tsv (one row per selected file).

Rule (documented in README.md):
  * keep only open-access TCGA-* RNA-Seq files named
    *.rna_seq.augmented_star_gene_counts.tsv with exactly one case and one sample;
  * the sample must be the project's primary-tumor sample type:
    "Primary Tumor", except TCGA-LAML whose tumors are
    "Primary Blood Derived Cancer - Peripheral Blood";
  * per project, sort by file_id ascending and keep the first PER_PROJECT files,
    at most one file per case (replicate aliquots / re-sequenced portions of
    the same case are skipped so no near-duplicate profiles enter);
  * order the selection by (project_id, file_id).
"""
import argparse
import collections
import json
import sys

COLUMNS = [
    "file_id", "file_name", "md5sum", "file_size", "project_id",
    "case_id", "case_submitter_id", "sample_submitter_id", "aliquot_submitter_id",
    "sample_type", "data_release",
]
SUFFIX = ".rna_seq.augmented_star_gene_counts.tsv"


def tumor_type(project: str) -> str:
    return ("Primary Blood Derived Cancer - Peripheral Blood"
            if project == "TCGA-LAML" else "Primary Tumor")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-project", type=int, default=12)
    ap.add_argument("--out", required=True)
    ap.add_argument("pages", nargs="+")
    args = ap.parse_args()

    hits = []
    for page in args.pages:
        with open(page, encoding="utf-8") as fh:
            hits.extend(json.load(fh)["data"]["hits"])
    seen = set()
    pool = collections.defaultdict(list)
    skipped = collections.Counter()
    for h in hits:
        if h["file_id"] in seen:
            raise SystemExit(f"duplicate file_id in listing: {h['file_id']}")
        seen.add(h["file_id"])
        if h.get("access", "open") != "open" or h.get("experimental_strategy") != "RNA-Seq":
            skipped["access_or_strategy"] += 1
            continue
        if not h["file_name"].endswith(SUFFIX):
            skipped["file_name"] += 1
            continue
        cases = h.get("cases") or []
        if len(cases) != 1:
            skipped["case_count"] += 1
            continue
        case = cases[0]
        project = case["project"]["project_id"]
        if not project.startswith("TCGA-"):
            skipped["program"] += 1
            continue
        samples = case.get("samples") or []
        if len(samples) != 1:
            skipped["sample_count"] += 1
            continue
        s = samples[0]
        if s.get("sample_type") != tumor_type(project):
            skipped["sample_type"] += 1
            continue
        aliquots = [a["submitter_id"] for p in s.get("portions") or []
                    for an in p.get("analytes") or [] for a in an.get("aliquots") or []]
        if len(aliquots) != 1:
            skipped["aliquot_count"] += 1
            continue
        pool[project].append({
            "file_id": h["file_id"],
            "file_name": h["file_name"],
            "md5sum": h["md5sum"],
            "file_size": str(h["file_size"]),
            "project_id": project,
            "case_id": case["case_id"],
            "case_submitter_id": case.get("submitter_id", ""),
            "sample_submitter_id": s["submitter_id"],
            "aliquot_submitter_id": aliquots[0],
            "sample_type": s["sample_type"],
            "data_release": h.get("data_release", ""),
        })

    selected = []
    for project in sorted(pool):
        rows = sorted(pool[project], key=lambda r: r["file_id"])
        cases = set()
        kept = 0
        for r in rows:
            if kept >= args.per_project:
                break
            if r["case_id"] in cases:
                skipped["duplicate_case"] += 1
                continue
            cases.add(r["case_id"])
            selected.append(r)
            kept += 1
        if kept < args.per_project:
            print(f"warning: {project} has only {kept} eligible files", file=sys.stderr)

    with open(args.out, "w", encoding="utf-8") as out:
        out.write("\t".join(COLUMNS) + "\n")
        for r in selected:
            out.write("\t".join(r[c] for c in COLUMNS) + "\n")
    total = sum(int(r["file_size"]) for r in selected)
    print(f"listing={len(hits)} projects={len(pool)} selected={len(selected)} "
          f"tsv_bytes={total} pool_sizes={ {p: len(v) for p, v in sorted(pool.items())} } "
          f"skipped={dict(skipped)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
