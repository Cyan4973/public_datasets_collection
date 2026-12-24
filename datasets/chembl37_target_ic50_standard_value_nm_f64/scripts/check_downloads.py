#!/usr/bin/env python3
"""Whole-download validation for chembl37_target_ic50_standard_value_nm_f64.

usage: check_downloads.py TARGETS_TSV PAGE_DIR SUMMARY_JSON

For every pinned target: all ceil(total/1000) pages present, row count equals
the pinned total_count, activity_id strictly increasing across pages, and no
activity_id shared between targets. Writes a per-target summary with the
SHA-256 of the concatenated page bytes.
"""
import hashlib
import json
import os
import sys

LIMIT = 1000


def main():
    targets_tsv, page_dir, summary_path = sys.argv[1:4]
    targets = []
    with open(targets_tsv, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            tid, total = line.rstrip("\n").split("\t")[:2]
            targets.append((tid, int(total)))
    seen = set()
    out = {"targets": [], "total_rows": 0, "total_page_bytes": 0, "pages": 0}
    for tid, total in targets:
        h = hashlib.sha256()
        prev = -1
        rows = 0
        nbytes = 0
        npages = (total + LIMIT - 1) // LIMIT
        for p in range(npages):
            path = os.path.join(page_dir, tid, f"{p * LIMIT:06d}.json")
            with open(path, "rb") as fh:
                raw = fh.read()
            h.update(raw)
            nbytes += len(raw)
            doc = json.loads(raw)
            if doc["page_meta"]["total_count"] != total:
                raise SystemExit(f"FATAL {tid}: page {p} total_count drift")
            for a in doc["activities"]:
                aid = a["activity_id"]
                if aid <= prev:
                    raise SystemExit(f"FATAL {tid}: activity_id {aid} not increasing across pages")
                if aid in seen:
                    raise SystemExit(f"FATAL {tid}: activity_id {aid} appears under two targets")
                seen.add(aid)
                prev = aid
                rows += 1
        extra = os.path.join(page_dir, tid, f"{npages * LIMIT:06d}.json")
        if os.path.exists(extra):
            raise SystemExit(f"FATAL {tid}: unexpected extra page {extra}")
        if rows != total:
            raise SystemExit(f"FATAL {tid}: {rows} rows != pinned {total}")
        out["targets"].append({"target_chembl_id": tid, "rows": rows, "pages": npages,
                               "page_bytes": nbytes, "pages_sha256": h.hexdigest()})
        out["total_rows"] += rows
        out["total_page_bytes"] += nbytes
        out["pages"] += npages
    with open(summary_path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    os.replace(summary_path + ".tmp", summary_path)
    print(f"downloads ok: targets={len(targets)} pages={out['pages']} rows={out['total_rows']} "
          f"bytes={out['total_page_bytes']}")


if __name__ == "__main__":
    main()
