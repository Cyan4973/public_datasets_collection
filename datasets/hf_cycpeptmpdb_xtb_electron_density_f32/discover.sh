#!/usr/bin/env bash
# Documentation of how scripts/selection.tsv was resolved (not part of the
# acceptance path). Small metadata requests only: metadata.csv (2.6 MB) and the
# HF paths-info API for the 80 selected NPZ files. Writes the TSV to stdout.
#
# Rule: keep metadata rows matching the homogeneity filter (all 5,137 rows at
# this revision), then take every 64th row starting at row 0, 80 rows total.
# The HF LFS oid (SHA-256 of the file) equals the metadata npz_sha256 column
# for every selected file.
set -euo pipefail

REVISION="5be9883603f2fad7264db71fecca7418ec8e465d"
REPO="yjs666/CycPeptMPDB-4D-Electron-Density"
WORK="$(mktemp -d /tmp/cycpept_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

curl -fsSL --max-time 120 -o "$WORK/metadata.csv" \
  "https://huggingface.co/datasets/$REPO/resolve/$REVISION/metadata.csv"

python3 -I - "$WORK/metadata.csv" > "$WORK/paths.txt" <<'PY'
import csv, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8-sig")))
for row in rows[::64][:80]:
    print(row["npz_file"])
PY

form="$(python3 -I -c 'import sys; print("&".join("paths=" + l.strip() for l in open(sys.argv[1])))' "$WORK/paths.txt")"
curl -fsS --max-time 60 -X POST \
  -H 'Content-Type: application/x-www-form-urlencoded' --data "$form" \
  -o "$WORK/paths_info.json" \
  "https://huggingface.co/api/datasets/$REPO/paths-info/$REVISION"

python3 -I - "$WORK/metadata.csv" "$WORK/paths_info.json" <<'PY'
import csv, json, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8-sig")))
info = {e["path"]: e for e in json.load(open(sys.argv[2]))}
print("metadata_row\tsample_id\tnpz_file\tsize_bytes\tsha256")
for index in range(0, 64 * 80, 64):
    row = rows[index]
    entry = info[row["npz_file"]]
    if entry["lfs"]["oid"] != row["npz_sha256"]:
        raise SystemExit(f"LFS oid != npz_sha256 for {row['npz_file']}")
    print(f"{index}\t{row['sample_id']}\t{row['npz_file']}\t{entry['size']}\t{entry['lfs']['oid']}")
PY
