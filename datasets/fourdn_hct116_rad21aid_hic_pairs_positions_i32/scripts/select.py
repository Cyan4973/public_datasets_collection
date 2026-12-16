#!/usr/bin/env python3
"""Deterministic file selection from the 4DN portal search JSON.

Input: the JSON returned by the 4DN search query in download.sh (released
FileProcessed pairs files of file_type 'contact list-replicate' whose
experimental lab is Rafael Casellas, NIH).

Rule:
  1. keep files with
       track_and_facet_info.experimental_lab  == 'Rafael Casellas, NIH'
       track_and_facet_info.biosource_name    == 'HCT116 with Crispr generated mClover and AID-tagged RAD21'
       track_and_facet_info.dataset           == 'Hi-C on RAD21-AID tagged HCT-116'
       track_and_facet_info.experiment_type   == 'in situ Hi-C'
       track_and_facet_info.assay_info        == 'MboI'
       track_and_facet_info.experiment_bucket == 'HiC Processing Pipeline - v0.3.0'
       file_type == 'contact list-replicate', genome_assembly == 'GRCh38',
       status == 'released'
     (the bucket filter keeps the 2024 DCIC v0.3.0 reprocessing and drops the
     2018 'processed file' copies of the same replicates, which are re-runs of
     the same reads);
  2. group by track_and_facet_info.condition;
  3. per condition keep the single file with the smallest (file_size, accession).

Usage:
  select.py derive PORTAL_JSON > selection.tsv
  select.py check PORTAL_JSON PINNED_TSV   (fatal if a pinned file vanished or
                                            changed; warning if the rule now
                                            picks a different set)
"""
import json
import re
import sys

FIELDS = ["accession", "condition_slug", "condition", "replicate_info", "experiment",
          "file_size", "md5sum", "pairsqc_total_reads", "open_data_url"]
WANT = {
    "experimental_lab": "Rafael Casellas, NIH",
    "biosource_name": "HCT116 with Crispr generated mClover and AID-tagged RAD21",
    "dataset": "Hi-C on RAD21-AID tagged HCT-116",
    "experiment_type": "in situ Hi-C",
    "assay_info": "MboI",
    "experiment_bucket": "HiC Processing Pipeline - v0.3.0",
}


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def qualifying(graph):
    out = []
    for x in graph:
        t = x.get("track_and_facet_info") or {}
        if any(t.get(k) != v for k, v in WANT.items()):
            continue
        if x.get("file_type") != "contact list-replicate" or x.get("genome_assembly") != "GRCh38":
            continue
        if x.get("status") != "released":
            continue
        out.append(x)
    return out


def derive(graph):
    q = qualifying(graph)
    by_cond = {}
    for x in q:
        by_cond.setdefault(x["track_and_facet_info"]["condition"], []).append(x)
    rows = []
    for cond in sorted(by_cond):
        x = min(by_cond[cond], key=lambda y: (int(y["file_size"]), y["accession"]))
        exps = x.get("experiments") or [{}]
        rows.append({
            "accession": x["accession"],
            "condition_slug": slug(cond),
            "condition": cond,
            "replicate_info": x["track_and_facet_info"].get("replicate_info", ""),
            "experiment": exps[0].get("accession", ""),
            "file_size": str(int(x["file_size"])),
            "md5sum": x["md5sum"],
            "pairsqc_total_reads": str((x.get("quality_metric") or {}).get("Total reads", "")),
            "open_data_url": x["open_data_url"],
        })
    return q, rows


def load_tsv(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    hdr = lines[0].split("\t")
    if hdr != FIELDS:
        raise SystemExit(f"{path}: unexpected header {hdr}")
    return [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l.strip()]


def main():
    mode, portal = sys.argv[1], sys.argv[2]
    doc = json.load(open(portal, encoding="utf-8"))
    graph = doc.get("@graph")
    if not isinstance(graph, list) or not graph:
        raise SystemExit("portal JSON has no @graph")
    q, rows = derive(graph)
    if mode == "derive":
        print("\t".join(FIELDS))
        for r in rows:
            print("\t".join(r[f] for f in FIELDS))
        print(f"qualifying={len(q)} conditions={len(rows)} bytes={sum(int(r['file_size']) for r in rows)}",
              file=sys.stderr)
        return
    if mode != "check":
        raise SystemExit("mode must be derive or check")
    pinned = load_tsv(sys.argv[3])
    by_acc = {x["accession"]: x for x in q}
    for p in pinned:
        x = by_acc.get(p["accession"])
        if x is None:
            raise SystemExit(f"pinned {p['accession']} no longer qualifies (not released / metadata changed)")
        if str(int(x["file_size"])) != p["file_size"] or x["md5sum"] != p["md5sum"]:
            raise SystemExit(f"pinned {p['accession']}: portal size/md5 changed")
        if x["open_data_url"] != p["open_data_url"]:
            raise SystemExit(f"pinned {p['accession']}: open_data_url changed")
        if x["track_and_facet_info"]["condition"] != p["condition"]:
            raise SystemExit(f"pinned {p['accession']}: condition changed")
    if [r["accession"] for r in rows] != [p["accession"] for p in pinned]:
        print("WARNING: the selection rule now picks a different file set than the pinned one; "
              "the pinned set is still intact and is used", file=sys.stderr)
    print(f"selection_ok=1 qualifying={len(q)} pinned={len(pinned)}")


if __name__ == "__main__":
    main()
