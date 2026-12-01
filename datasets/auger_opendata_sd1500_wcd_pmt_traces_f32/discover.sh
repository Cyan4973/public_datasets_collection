#!/usr/bin/env bash
# Documentation of how events.tsv was resolved (2026-11-30). Not run by the
# pipeline; re-run only to audit selection drift. Writes under
# $DATA_DIR/discovery/<id>/ and never edits the recipe.
#
# 1. display_selection.php?evsel=1 (SD-1500 vertical, no cuts) returns JSON
#    {"success":1,"count":22731,"selection":"<a ... data-evid=\"<id>\" ...>"}.
#    The 22,731 data-evid values are unique and already ascending; the
#    newline-joined list (trailing newline) had SHA-256
#    1779029dcee8476e1cb7353912faeaa9b4d2617f18b7c9835df0738f431bb9ad.
# 2. Deterministic stride: every 19th id starting at index 0 -> 1,197 ids
#    (040034054600 ... ), newline-joined SHA-256
#    9bda4f1b67a262184fcae435404bc71cb551aa3056fc91b005a14930c16126d2.
# 3. HEAD releases/3/data/dataSD1500/Auger_<id>.json for each -> HTTP 200,
#    Content-Length / ETag / Last-Modified pinned in events.tsv
#    (total 449,763,710 bytes; all Last-Modified 18 Jan 2024).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="auger_opendata_sd1500_wcd_pmt_traces_f32"
OUT="$DATA_ROOT/discovery/$DATASET_ID"
mkdir -p "$OUT"

curl -fsS --max-time 300 -o "$OUT/selection_evsel1.json" \
  'https://opendata.auger.org/display_selection.php?evsel=1&nbmin=&nbmax=&emin=&emax=&thetamin=&thetamax=&gpsmin=&gpsmax='
python3 -I - "$OUT" <<'PY'
import json, re, sys
from pathlib import Path
out = Path(sys.argv[1])
doc = json.loads((out / "selection_evsel1.json").read_text())
ids = re.findall(r'data-evid="(\d+)"', doc["selection"])
assert doc["count"] == len(ids) == len(set(ids)) and ids == sorted(ids), (doc["count"], len(ids))
(out / "ids.txt").write_text("\n".join(ids) + "\n")
(out / "stride.txt").write_text("\n".join(ids[::19]) + "\n")
print(f"selection count={len(ids)} stride={len(ids[::19])}")
PY
sha256sum "$OUT/ids.txt" "$OUT/stride.txt"

printf 'evid\tcontent_length\tetag\tlast_modified\n' > "$OUT/events.tsv"
while read -r evid; do
  headers="$(curl -fsSI --max-time 60 --retry 3 "https://opendata.auger.org/releases/3/data/dataSD1500/Auger_${evid}.json" | tr -d '\r')"
  length="$(printf '%s\n' "$headers" | awk -F': ' 'tolower($1)=="content-length"{print $2}' | tail -1)"
  etag="$(printf '%s\n' "$headers" | awk -F': ' 'tolower($1)=="etag"{print $2}' | tail -1)"
  modified="$(printf '%s\n' "$headers" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -1)"
  printf '%s\t%s\t%s\t%s\n' "$evid" "$length" "$etag" "$modified" >> "$OUT/events.tsv"
  sleep 0.1
done < "$OUT/stride.txt"
echo "wrote $OUT/events.tsv; diff it against the recipe's events.tsv"
