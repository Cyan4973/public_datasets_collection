"""Validate the downloaded SPARC 33 files against the pinned inventory.

Per subject: exact size and SHA-256 (base64, as published by the Pennsieve
browse API) of the data .txt and the _params.txt; the data file must start
with a numeric tab-separated row; the params file must state a 10 Hz sample
rate, mmHg units, 1 cm sensor spacing and, when present, calibration status
"calibrated". Also checks the pinned Description_of_data_files.docx. Invalid
files are deleted so a re-run of download.sh refetches them. Writes
download_inventory.json (subject ids only, no source file names).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrm_common as C  # noqa: E402

FIRST_ROW_RE = re.compile(rb"^-?\d+(\.\d+)?\t-?\d+(\.\d+)?\t")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", required=True)
    args = parser.parse_args()
    problems = []
    files_out = []
    total = 0
    for row in C.read_inventory():
        subject = row["subject"]
        entry = {"subject": subject}
        for kind in ("data", "params"):
            path = C.data_path(args.download_dir, subject) if kind == "data" else C.params_path(args.download_dir, subject)
            if not os.path.isfile(path):
                problems.append(f"{subject} {kind}: missing")
                continue
            bad = None
            size = os.path.getsize(path)
            if size != row[f"{kind}_size"]:
                bad = f"size {size} != {row[kind + '_size']}"
            elif C.sha256_b64(path) != row[f"{kind}_sha256"]:
                bad = "sha256 mismatch"
            elif kind == "data":
                with open(path, "rb") as handle:
                    head = handle.read(4096)
                if not FIRST_ROW_RE.match(head):
                    bad = "data file does not start with a numeric tab-separated row"
            else:
                with open(path, "rb") as handle:
                    text = handle.read().decode("latin-1")
                try:
                    entry["params"] = C.check_params(text)
                except ValueError as exc:
                    bad = str(exc)
            if bad:
                problems.append(f"{subject} {kind}: {bad}")
                os.remove(path)
                continue
            entry[f"{kind}_size_bytes"] = size
            entry[f"{kind}_sha256_b64"] = row[f"{kind}_sha256"]
            total += size
        files_out.append(entry)
    docs = os.path.join(args.download_dir, "docs", "Description_of_data_files.docx")
    if not os.path.isfile(docs):
        problems.append("docs: missing Description_of_data_files.docx")
    elif os.path.getsize(docs) != C.DOCS_SIZE or C.sha256_b64(docs) != C.DOCS_SHA256_B64:
        problems.append("docs: Description_of_data_files.docx size/sha256 mismatch")
        os.remove(docs)
    if problems:
        for p in problems:
            print("INVALID", p, file=sys.stderr)
        print(f"{len(problems)} invalid/missing files (deleted where present); re-run download.sh", file=sys.stderr)
        return 1
    out = {
        "dataset_id": C.DATASET_ID,
        "pennsieve_dataset": C.PENNSIEVE_DATASET,
        "pennsieve_version": C.PENNSIEVE_VERSION,
        "subject_count": len(files_out),
        "total_primary_bytes": total,
        "subjects": files_out,
    }
    with open(os.path.join(args.download_dir, "download_inventory.json"), "w", encoding="utf-8") as handle:
        json.dump(out, handle, indent=1)
    print(f"validated {len(files_out)} recordings (+ params), {total} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
