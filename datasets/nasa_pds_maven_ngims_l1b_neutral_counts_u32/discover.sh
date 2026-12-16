#!/usr/bin/env bash
# Documents how files.tsv was resolved (not part of download/build/verify).
# 1. fetch the PDS4 l1b collection inventory (collection_ngims_l1b_inventory.csv)
# 2. scripts/select_files.py picks: 170 evenly spaced osnb products by TID,
#    then finalize drops 15 high-altitude passes (HIGH_ALTITUDE_TIDS) -> 155
#    (the experiment number in the file name; NOT the orbit number)
# 3. HEAD each pick (exact Content-Length) and fetch its PDS4 XML label
#    (Table_Delimited records, header length, start/stop time).  The server
#    often returns an empty reply on new connections, so all requests of a
#    step go through ONE curl invocation (connection reuse) with retries.
# 4. scripts/select_files.py finalize -> files.tsv (written to $2)
# The label <file_size> is NOT used: it is stale by a few hundred bytes for
# these v09_r01 files (e.g. TID 18712: label 14,435,791 vs served
# 14,435,323 bytes); the served Content-Length and label record count are pinned.
# Usage: bash discover.sh /tmp/autocollect/<id>/discover staging/<id>/files.tsv
set -euo pipefail
OUT="${1:?scratch dir}"
DEST="${2:?files.tsv destination}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://atmos.nmsu.edu/PDS/data/PDS4/MAVEN/ngims_bundle/l1b"
UA="openzl-public-datasets-maven-ngims/1.0"
CURL=(curl -fsS -L --max-time 120 --retry 8 --retry-delay 3 --retry-all-errors -A "$UA")
mkdir -p "$OUT/heads" "$OUT/labels"
[ -s "$OUT/collection_ngims_l1b_inventory.csv" ] || \
  "${CURL[@]}" "$BASE/collection_ngims_l1b_inventory.csv" -o "$OUT/collection_ngims_l1b_inventory.csv"
python3 -I "$HERE/scripts/select_files.py" picks "$OUT"
: > "$OUT/heads.cfg"
: > "$OUT/labels.cfg"
while IFS=$'\t' read -r _pos _tid d f; do
  x="${f%.csv}.xml"
  if ! grep -qi '^HTTP/[0-9.]* 200' "$OUT/heads/$f.head" 2>/dev/null; then
    printf 'url = "%s/%s/%s"\noutput = "%s/heads/%s.head"\n' "$BASE" "$d" "$f" "$OUT" "$f" >> "$OUT/heads.cfg"
  fi
  if ! grep -q '</Product_Observational>' "$OUT/labels/$x" 2>/dev/null; then
    printf 'url = "%s/%s/%s"\noutput = "%s/labels/%s"\n' "$BASE" "$d" "$x" "$OUT" "$x" >> "$OUT/labels.cfg"
  fi
done < <(tail -n +2 "$OUT/picks.tsv")
[ -s "$OUT/heads.cfg" ] && "${CURL[@]}" -I --config "$OUT/heads.cfg"
[ -s "$OUT/labels.cfg" ] && "${CURL[@]}" --config "$OUT/labels.cfg"
python3 -I "$HERE/scripts/select_files.py" finalize "$OUT" "$DEST"
