#!/usr/bin/env python3
"""Resolve the frozen sources.tsv from the ENCODE search JSON (used by discover.sh).

candidates SEARCH_JSON OUT_TSV
    Explicit filters on every file object (the search query is not trusted):
    file_format hic, output_type 'contact matrix', assay_term_name 'HiC',
    assay_title 'in situ Hi-C' or 'intact Hi-C' (dilution Hi-C, ChIA-PET and
    any other assay excluded), assembly GRCh38, lab 'ENCODE Processing
    Pipeline', status released, submitted_file_name '*/inter_1.hic' (the
    pipeline's standard contact matrix; MAPQ-variant and haplotype-specific
    outputs carry other output_types and names). Then one file per
    biosample_ontology.term_name: the largest file_size (ties: lowest
    accession).

finalize CANDIDATES_TSV PROBE_DIR MIN_CHR1_SUM OUT_TSV
    Reads each candidate's probed header / master index / chr1 matrix
    metadata, rejects any version != 9, records footer (master index)
    position, read pairs and the chr1 1 Mb sumCounts, and keeps files with
    chr1 1 Mb sumCounts >= MIN_CHR1_SUM.
"""
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hic  # noqa: E402

ASSAY_TITLES = {"in situ Hi-C", "intact Hi-C"}
CAND_COLS = ["accession", "experiment", "biosample_term_name", "biosample_classification",
             "assay_title", "analysis", "file_size", "md5sum", "url"]


def candidates(search_json, out_tsv):
    g = json.load(open(search_json))["@graph"]
    keep = []
    rej = {}
    for f in g:
        why = None
        if f.get("file_format") != "hic":
            why = "file_format"
        elif f.get("output_type") != "contact matrix":
            why = "output_type"
        elif f.get("assay_term_name") != "HiC":
            why = "assay_term_name"
        elif f.get("assay_title") not in ASSAY_TITLES:
            why = "assay_title:" + str(f.get("assay_title"))
        elif f.get("assembly") != "GRCh38":
            why = "assembly"
        elif (f.get("lab") or {}).get("title") != "ENCODE Processing Pipeline":
            why = "lab"
        elif f.get("status") != "released" or f.get("no_file_available"):
            why = "status"
        elif not str(f.get("submitted_file_name", "")).endswith("/inter_1.hic"):
            why = "submitted_file_name"
        if why:
            rej[why] = rej.get(why, 0) + 1
            continue
        keep.append(f)
    by_bs = {}
    for f in keep:
        by_bs.setdefault(f["biosample_ontology"]["term_name"], []).append(f)
    rows = []
    for term, fs in sorted(by_bs.items()):
        fs.sort(key=lambda f: (-int(f["file_size"]), f["accession"]))
        f = fs[0]
        url = f["cloud_metadata"]["url"]
        assert url.startswith("https://encode-public.s3.amazonaws.com/") and url.endswith(f"/{f['accession']}.hic"), url
        assert int(f["cloud_metadata"]["file_size"]) == int(f["file_size"])
        rows.append({
            "accession": f["accession"],
            "experiment": f["dataset"].strip("/").split("/")[-1],
            "biosample_term_name": term,
            "biosample_classification": f["biosample_ontology"].get("classification", ""),
            "assay_title": f["assay_title"],
            "analysis": ";".join(sorted({a.get("title", "") for a in f.get("analyses", [])})),
            "file_size": int(f["file_size"]),
            "md5sum": f["md5sum"],
            "url": url,
        })
    with open(out_tsv, "w", newline="") as fh:
        w = csv.DictWriter(fh, CAND_COLS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"files={len(g)} kept={len(keep)} rejected={rej} biosamples={len(rows)}", file=sys.stderr)


def finalize(cand_tsv, probe_dir, min_sum, out_tsv):
    min_sum = float(min_sum)
    rows = list(csv.DictReader(open(cand_tsv), delimiter="\t"))
    out = []
    dropped = []
    for r in rows:
        d = os.path.join(probe_dir, r["accession"])
        h = hic.parse_header(open(os.path.join(d, "head.bin"), "rb").read())
        if h["version"] != 9:
            raise SystemExit(f"{r['accession']}: version {h['version']}")
        if h["genome"] != "hg38" or hic.TARGET_BIN not in h["bp_res"]:
            raise SystemExit(f"{r['accession']}: genome {h['genome']} res {h['bp_res']}")
        mi = hic.parse_master_index(open(os.path.join(d, "master.bin"), "rb").read())
        names = [c[0] for c in h["chroms"]]
        i = names.index("chr1")
        pos, size = mi["entries"][f"{i}_{i}"]
        meta = hic.parse_matrix_meta(open(os.path.join(d, "chr1_meta.bin"), "rb").read())
        s = meta["target"]["sum_counts"]
        r = dict(r)
        r.update({"version": h["version"], "footer_pos": h["footer_pos"],
                  "read_pairs": hic.read_pairs(h) or "NA", "chr1_sum_1mb": int(s),
                  "software": h["attributes"].get("software", "").replace("\t", " ")})
        for k, v in r.items():
            if str(v) == "" or "\t" in str(v):
                raise SystemExit(f"{r['accession']}: empty or tab-containing field {k}")
        if s >= min_sum:
            out.append(r)
        else:
            dropped.append((r["accession"], r["biosample_term_name"], int(s)))
    cols = CAND_COLS + ["version", "footer_pos", "read_pairs", "chr1_sum_1mb", "software"]
    with open(out_tsv, "w", newline="") as fh:
        w = csv.DictWriter(fh, cols, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print(f"candidates={len(rows)} kept={len(out)} below_threshold={len(dropped)} (min chr1 1Mb sumCounts {min_sum:g})", file=sys.stderr)
    for a, t, s in dropped:
        print(f"  dropped {a} '{t}' chr1_sum_1mb={s}", file=sys.stderr)


def probe_head(path):
    try:
        h = hic.parse_header(open(path, "rb").read())
    except hic.Truncated:
        print("more")
        return
    print(h["footer_pos"], [c[0] for c in h["chroms"]].index("chr1"))


def probe_master(path, c1):
    m = hic.parse_master_index(open(path, "rb").read())
    print(m["entries"][f"{c1}_{c1}"][0])


if __name__ == "__main__":
    if sys.argv[1:2] == ["probe-head"] and len(sys.argv) == 3:
        probe_head(sys.argv[2])
    elif sys.argv[1:2] == ["probe-master"] and len(sys.argv) == 4:
        probe_master(sys.argv[2], sys.argv[3])
    elif sys.argv[1:2] == ["candidates"] and len(sys.argv) == 4:
        candidates(sys.argv[2], sys.argv[3])
    elif sys.argv[1:2] == ["finalize"] and len(sys.argv) == 6:
        finalize(*sys.argv[2:6])
    else:
        sys.exit(__doc__)
