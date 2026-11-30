#!/usr/bin/env python3
"""Pin NCEI paleo-search study metadata into sources.tsv (no network I/O).

  next   PAGE.json                 print page[0].next of a search.json page
  pin    SOURCES META_DIR          add study_code, data_license_url,
                                   declared_variable columns to SOURCES in place
  missing SOURCES                  print the file stems of rows still unmatched

Every saved search.json page under META_DIR (bulk pages and per-study
fallback pages) is walked: study[].site[].paleoData[].dataFile[]. A dataFile
matches a pinned row when its fileUrl path suffix after
'/treering/measurements/' equals '<region>/<filename>' (host ignored).
declared_variable is the set of non-age cvWhat values of that exact dataFile,
joined with ' | ' ('<none_declared>' when the file declares no variables);
rows that no study lists get declared_variable '<no_metadata>'. Column order
(study_code, data_license_url, declared_variable) keeps the possibly empty
license field off the line end. When several studies list
the same file, the owning ITRDB study (studyCode == file stem) wins; without
one, disagreeing values are pinned as '<conflict>'.
"""

import csv
import glob
import json
import os
import sys

BASE_COLS = ["region", "filename", "size_bytes", "last_modified", "url"]
META_COLS = ["study_code", "data_license_url", "declared_variable"]
NO_DECL = "<none_declared>"
NO_CODE = "<none>"
MARK = "/treering/measurements/"
NO_META = "<no_metadata>"


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    return rows


def write_rows(path, rows):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\t".join(BASE_COLS + META_COLS) + "\n")
        for r in rows:
            fh.write("\t".join(str(r.get(c, "")) for c in BASE_COLS + META_COLS) + "\n")
    os.replace(tmp, path)


def walk(meta_dir):
    """Map '<region>/<file>' -> list of (declared, license, study_code)."""
    out = {}
    pages = sorted(glob.glob(os.path.join(meta_dir, "*.json")))
    if not pages:
        raise SystemExit(f"no metadata pages in {meta_dir}")
    for p in pages:
        if os.path.getsize(p) == 0:  # per-study query with an empty answer
            continue
        d = json.load(open(p, encoding="utf-8"))
        for s in d.get("study") or []:
            lic = (s.get("dataLicenseUrl") or "").strip()
            code = (s.get("studyCode") or "").strip()
            for site in s.get("site") or []:
                for pd in site.get("paleoData") or []:
                    for f in pd.get("dataFile") or []:
                        url = f.get("fileUrl") or ""
                        if MARK not in url:
                            continue
                        key = url.split(MARK, 1)[1]
                        whats = sorted({(v.get("cvWhat") or "").strip()
                                        for v in f.get("variables") or []}
                                       - {"", "age variable>age"})
                        rec = (" | ".join(whats), lic, code)
                        lst = out.setdefault(key, [])
                        if rec not in lst:
                            lst.append(rec)
    return out


def pin(sources, meta_dir):
    rows = read_rows(sources)
    meta = walk(meta_dir)
    n_match = n_conflict = 0
    for r in rows:
        recs = meta.get(f"{r['region']}/{r['filename']}")
        if not recs:
            r.update(declared_variable=NO_META, data_license_url="", study_code=NO_CODE)
            continue
        n_match += 1
        if len(recs) > 1:
            # Same file listed by several studies (e.g. a reconstruction study
            # linking the ITRDB files it used): prefer the owning ITRDB study,
            # whose studyCode equals the file stem; otherwise they must agree.
            n_conflict += 1
            own = [x for x in recs if x[2].upper() == r["filename"][:-4].upper()]
            if len(own) == 1:
                recs = own
            decl = {x[0] for x in recs}
            lic = {x[1] for x in recs}
            recs = [(decl.pop() if len(decl) == 1 else "<conflict>",
                     lic.pop() if len(lic) == 1 else "<conflict>",
                     ";".join(sorted({x[2] for x in recs})))]
        r.update(declared_variable=recs[0][0] or NO_DECL, data_license_url=recs[0][1],
                 study_code=recs[0][2] or NO_CODE)
    write_rows(sources, rows)
    print(f"rows={len(rows)} matched={n_match} unmatched={len(rows) - n_match} "
          f"multi_study={n_conflict}", file=sys.stderr)


def main():
    cmd = sys.argv[1]
    if cmd == "next":
        d = json.load(open(sys.argv[2], encoding="utf-8"))
        page = d.get("page") or [{}]
        print(page[0].get("next") or "")
    elif cmd == "pin":
        pin(sys.argv[2], sys.argv[3])
    elif cmd == "missing":
        for r in read_rows(sys.argv[2]):
            if r.get("declared_variable", NO_META) == NO_META:
                print(r["filename"][:-4])
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
