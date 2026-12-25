#!/usr/bin/env python3
"""Deterministically select the pinned miRNA quantification files from GDC /files pages.

Input: JSON pages returned by POST https://api.gdc.cancer.gov/files with filter
data_type = "miRNA Expression Quantification" AND access = open AND
cases.project.program.name = TCGA (see discover.sh).
Output: sources.tsv (one row per selected file).

Rule (documented in README.md; never looks at values):
  * open-access TCGA-* files, experimental_strategy "miRNA-Seq", workflow
    "BCGSC miRNA Profiling", platform "Illumina", file name ending in
    ".mirbase21.mirnas.quantification.txt" (the isoform files have a different
    data_type and are never listed; the 351 platform-less late re-releases
    named *.mirnaseq.mirnas.quantification.txt are excluded);
  * exactly one case, one sample, one aliquot per file;
  * the sample must be the project's primary-tumor sample type: "Primary Tumor",
    except TCGA-LAML whose tumors are
    "Primary Blood Derived Cancer - Peripheral Blood";
  * one file per case: the lowest file_id (lexicographic) among the case's
    eligible files;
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
SUFFIX = ".mirbase21.mirnas.quantification.txt"


def tumor_type(project: str) -> str:
    return ("Primary Blood Derived Cancer - Peripheral Blood"
            if project == "TCGA-LAML" else "Primary Tumor")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("pages", nargs="+")
    args = ap.parse_args()

    hits = []
    for page in args.pages:
        with open(page, encoding="utf-8") as fh:
            hits.extend(json.load(fh)["data"]["hits"])
    seen = set()
    by_case: dict[str, list[dict]] = collections.defaultdict(list)
    skipped = collections.Counter()
    for h in hits:
        if h["file_id"] in seen:
            raise SystemExit(f"duplicate file_id in listing: {h['file_id']}")
        seen.add(h["file_id"])
        if (h.get("access") != "open" or h.get("experimental_strategy") != "miRNA-Seq"
                or (h.get("analysis") or {}).get("workflow_type") != "BCGSC miRNA Profiling"):
            skipped["access_strategy_workflow"] += 1
            continue
        if h.get("platform") != "Illumina":
            skipped["platform"] += 1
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
        by_case[case["case_id"]].append({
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
    for rows in by_case.values():
        rows.sort(key=lambda r: r["file_id"])
        selected.append(rows[0])
        skipped["duplicate_case"] += len(rows) - 1
    selected.sort(key=lambda r: (r["project_id"], r["file_id"]))

    with open(args.out, "w", encoding="utf-8") as out:
        out.write("\t".join(COLUMNS) + "\n")
        for r in selected:
            out.write("\t".join(r[c] for c in COLUMNS) + "\n")
    total = sum(int(r["file_size"]) for r in selected)
    per_project = collections.Counter(r["project_id"] for r in selected)
    print(f"listing={len(hits)} selected={len(selected)} projects={len(per_project)} "
          f"txt_bytes={total} per_project={dict(sorted(per_project.items()))} "
          f"skipped={dict(skipped)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
