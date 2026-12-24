#!/usr/bin/env bash
# Download the pinned inputs of chembl37_target_ic50_standard_value_nm_f64:
#   1. ChEMBL REST status.json (must report ChEMBL_37 released 2026-05-01;
#      checked before and after the page loop),
#   2. the ChEMBL 37 release LICENSE (CC BY-SA 3.0 Unported) and
#      REQUIRED.ATTRIBUTION, pinned by size + SHA-256,
#   3. every 1000-row page of the projected, activity_id-ordered IC50 query for
#      each of the 100 pinned SINGLE PROTEIN targets in scripts/targets.tsv
#      (673 pages, 623,731 rows).
# Each page is fetched into a .part file, semantically validated
# (scripts/check_page.py: pinned total_count, offset, exact row count,
# strictly increasing activity_id, finite decimal standard_value) and only then
# renamed. Re-runs skip pages that already validate, so the run resumes.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="chembl37_target_ic50_standard_value_nm_f64"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
PAGE_DIR="$DOWNLOAD_DIR/pages"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-chembl37/1.0"
API="https://www.ebi.ac.uk/chembl/api/data"
REL="https://ftp.ebi.ac.uk/pub/databases/chembl/ChEMBLdb/releases/chembl_37"
TARGETS="$RECIPE_DIR/scripts/targets.tsv"
LIMIT=1000
mkdir -p "$PAGE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

CURL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
      --connect-timeout 30 --max-time 600 --user-agent "$UA")

check_status() {
  "${CURL[@]}" --output "$DOWNLOAD_DIR/status.json.part" "$API/status.json"
  python3 -I -c '
import json, sys
d = json.load(open(sys.argv[1]))
ver, rel = d.get("chembl_db_version"), d.get("chembl_release_date")
if ver != "ChEMBL_37" or rel != "2026-05-01":
    sys.exit("FATAL: ChEMBL release drift: %r %r" % (ver, rel))
if d.get("status") != "UP":
    sys.exit("FATAL: ChEMBL API status %r" % d.get("status"))
print("status ok", d["chembl_db_version"], d["chembl_release_date"], "activities", d.get("activities"))
' "$DOWNLOAD_DIR/status.json.part"
  mv "$DOWNLOAD_DIR/status.json.part" "$DOWNLOAD_DIR/status.json"
}

# 1. Release pin.
check_status

# 2. License + attribution from the versioned release directory.
while read -r name size sha; do
  dest="$DOWNLOAD_DIR/$name"
  if [ ! -f "$dest" ] || [ "$(stat -c %s "$dest")" != "$size" ]; then
    "${CURL[@]}" --output "$dest.part" "$REL/$name"
    mv "$dest.part" "$dest"
  fi
  [ "$(stat -c %s "$dest")" = "$size" ] || { echo "FATAL: $name size mismatch" >&2; exit 1; }
  printf '%s  %s\n' "$sha" "$dest" | sha256sum --check --status \
    || { echo "FATAL: $name sha256 mismatch" >&2; exit 1; }
  echo "release file ok name=$name bytes=$size"
done <<'EOF'
LICENSE 21142 f0c22ca33207ad8a85129a71f1454fcf8f2f71c99e68da5da01538210fa3ffba
REQUIRED.ATTRIBUTION 733 41eb0cf5eb2ceec5954db84f6c73969c7d928799fe39a7771140cdb0afc4a0df
EOF
grep -q 'Attribution-ShareAlike 3.0 Unported' "$DOWNLOAD_DIR/LICENSE" \
  || { echo "FATAL: LICENSE is not CC BY-SA 3.0 Unported" >&2; exit 1; }

# 3. Paged activity query per pinned target.
n_targets=0
n_fetched=0
n_kept=0
while IFS=$'\t' read -r tid total _org _name; do
  case "$tid" in ''|'#'*) continue ;; esac
  n_targets=$((n_targets + 1))
  mkdir -p "$PAGE_DIR/$tid"
  offset=0
  while [ "$offset" -lt "$total" ]; do
    dest="$PAGE_DIR/$tid/$(printf '%06d' "$offset").json"
    if [ -f "$dest" ] && python3 -I "$RECIPE_DIR/scripts/check_page.py" "$dest" "$tid" "$offset" "$total" 2>/dev/null; then
      n_kept=$((n_kept + 1))
    else
      url="$API/activity.json?target_chembl_id=$tid&standard_type=IC50&standard_relation=%3D&standard_units=nM&standard_value__isnull=false&only=activity_id,standard_value,data_validity_comment&order_by=activity_id&limit=$LIMIT&offset=$offset"
      attempt=0
      while :; do
        attempt=$((attempt + 1))
        rm -f "$dest.part"
        if "${CURL[@]}" --output "$dest.part" "$url" \
           && python3 -I "$RECIPE_DIR/scripts/check_page.py" "$dest.part" "$tid" "$offset" "$total"; then
          mv "$dest.part" "$dest"
          break
        fi
        if [ "$attempt" -ge 5 ]; then
          echo "FATAL: $tid offset=$offset failed validation/transport after $attempt attempts" >&2
          rm -f "$dest.part"
          exit 1
        fi
        echo "retry $tid offset=$offset attempt=$attempt" >&2
        sleep 10
      done
      n_fetched=$((n_fetched + 1))
    fi
    offset=$((offset + LIMIT))
  done
  echo "[$(date -Is)] target ok $n_targets $tid rows=$total fetched_pages=$n_fetched kept_pages=$n_kept"
done < "$TARGETS"
[ "$n_targets" = 100 ] || { echo "FATAL: expected 100 pinned targets, read $n_targets" >&2; exit 1; }

# 4. Cross-page validation + summary, then re-check the release pin.
python3 -I "$RECIPE_DIR/scripts/check_downloads.py" "$TARGETS" "$PAGE_DIR" "$DOWNLOAD_DIR/download_summary.json"
check_status
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
