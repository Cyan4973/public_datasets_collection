#!/usr/bin/env python3
"""Deterministically select the pinned ASCAT3 file subset from GDC /files listing pages.

Input: one or more JSON pages returned by POST https://api.gdc.cancer.gov/files
(filter data_type = "Gene Level Copy Number" AND analysis.workflow_type = "ASCAT3").
Output: sources.tsv (one row per selected file, with its download batch number).

Rule (documented in README.md):
  * keep only open-access, Affymetrix SNP 6.0, TCGA-* files with exactly one case
    whose two listed samples are one Tumor and one Normal sample;
  * keep at most one file per case and per tumor sample (already true upstream);
  * per project, sort by file_id ascending and keep the first PER_PROJECT files;
  * order the selection by (project_id, file_id) and assign batch = index // BATCH.
"""
import argparse
import collections
import json
import sys

COLUMNS = [
    "batch", "file_id", "file_name", "md5sum", "file_size", "project_id",
    "case_id", "case_submitter_id", "tumor_sample_submitter_id",
    "tumor_sample_type", "data_release",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-project", type=int, default=62)
    ap.add_argument("--batch-size", type=int, default=25)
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
        if h.get("access") != "open" or h.get("platform") != "Affymetrix SNP 6.0":
            skipped["access_or_platform"] += 1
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
        tumors = [s for s in samples if s.get("tissue_type") == "Tumor"]
        normals = [s for s in samples if s.get("tissue_type") == "Normal"]
        if len(samples) != 2 or len(tumors) != 1 or len(normals) != 1:
            skipped["sample_pair"] += 1
            continue
        if not h["file_name"].endswith(".ascat3.gene_level_copy_number.v36.tsv"):
            skipped["file_name"] += 1
            continue
        pool[project].append({
            "file_id": h["file_id"],
            "file_name": h["file_name"],
            "md5sum": h["md5sum"],
            "file_size": str(h["file_size"]),
            "project_id": project,
            "case_id": case["case_id"],
            "case_submitter_id": case.get("submitter_id", ""),
            "tumor_sample_submitter_id": tumors[0]["submitter_id"],
            "tumor_sample_type": tumors[0]["sample_type"],
            "data_release": h.get("data_release", ""),
        })

    selected = []
    for project in sorted(pool):
        rows = sorted(pool[project], key=lambda r: r["file_id"])
        cases, tumors = set(), set()
        kept = 0
        for r in rows:
            if kept >= args.per_project:
                break
            if r["case_id"] in cases or r["tumor_sample_submitter_id"] in tumors:
                skipped["duplicate_case_or_tumor"] += 1
                continue
            cases.add(r["case_id"])
            tumors.add(r["tumor_sample_submitter_id"])
            selected.append(r)
            kept += 1

    with open(args.out, "w", encoding="utf-8") as out:
        out.write("\t".join(COLUMNS) + "\n")
        for i, r in enumerate(selected):
            r["batch"] = f"{i // args.batch_size:03d}"
            out.write("\t".join(r[c] for c in COLUMNS) + "\n")
    total = sum(int(r["file_size"]) for r in selected)
    print(f"listing={len(hits)} projects={len(pool)} selected={len(selected)} "
          f"tsv_bytes={total} skipped={dict(skipped)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
