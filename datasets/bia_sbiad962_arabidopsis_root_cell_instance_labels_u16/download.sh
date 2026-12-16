#!/usr/bin/env bash
# Download the 9 pinned S-BIAD962 corrected-segmentation TIFF volumes (whole
# files, ~795 MB) plus the study JSON and annotation file list used to validate
# license, listing and sizes. Every TIFF is fetched resumably into a .part file,
# then size- and layout-validated (all IFDs) before being renamed into place.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bia_sbiad962_arabidopsis_root_cell_instance_labels_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
TOOL="$RECIPE_DIR/scripts/tiff_stack.py"
BASE="https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/962/S-BIAD962"
UA="openzl-public-datasets-bia-sbiad962/1.0"
MAX_ATTEMPTS=10

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/tiff" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# ftp.ebi.ac.uk intermittently answers 503 (through proxies) or truncates;
# every transfer is retried.
small_get() {
  local url="$1" out="$2" attempt
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    if curl --fail --silent --show-error --location --user-agent "$UA" \
        --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 \
        --max-filesize 10000000 --output "$out.part" "$url"; then
      mv "$out.part" "$out"
      return 0
    fi
    echo "retry small_get attempt=$attempt url=$url"
    sleep $((attempt * 5))
  done
  echo "FATAL: could not fetch $url" >&2
  return 1
}

small_get "$BASE/S-BIAD962.json" "$DOWNLOAD_DIR/meta/S-BIAD962.json"
python3 -I "$TOOL" study "$DOWNLOAD_DIR/meta/S-BIAD962.json"
small_get "$BASE/Files/annotation_file_list.json" "$DOWNLOAD_DIR/meta/annotation_file_list.json"
python3 -I "$TOOL" filelist "$DOWNLOAD_DIR/meta/annotation_file_list.json" "$SELECTION"

# Drop TIFFs left over from an earlier selection (e.g. the excluded,
# partially annotated Venus_rep1 Ler_FLCVenus_root2.tif) so the download
# directory holds only declared resources.
while IFS= read -r -d '' f; do
  rel="${f#"$DOWNLOAD_DIR/tiff/"}"; rel="${rel%.sha256}"; rel="${rel%.part}"
  rep="${rel%%/*}"; name="${rel#*/}"
  if ! awk -F'\t' -v r="$rep" -v n="$name" '$1==r && $2==n {found=1} END {exit !found}' "$SELECTION"; then
    echo "remove_unselected $rel"
    rm -f "$f"
  fi
done < <(find "$DOWNLOAD_DIR/tiff" -type f -print0)

declare -i n_done=0 n_total=0
while IFS=$'\t' read -r -u 3 rep name geno root size etag slices off0 sha; do
  case "$rep" in ''|'#'*) continue ;; esac
  n_total+=1
  url="$BASE/Files/S-BIAD425/segmentations/$rep/corrected_segmentations/$name"
  mkdir -p "$DOWNLOAD_DIR/tiff/$rep"
  out="$DOWNLOAD_DIR/tiff/$rep/$name"
  if [ -s "$out" ] && [ -s "$out.sha256" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "cache_hit $rep/$name"
  else
    part="$out.part"
    touch "$part"
    ok=0
    for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
      have="$(stat -c %s "$part")"
      if [ "$have" -gt "$size" ]; then
        echo "oversized part ($have > $size), restarting $name"
        rm -f "$part"; touch "$part"; have=0
      fi
      if [ "$have" -eq "$size" ]; then ok=1; break; fi
      echo "fetch $rep/$name from byte $have of $size (attempt $attempt)"
      curl --fail --location --silent --show-error --user-agent "$UA" \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --output "$part" "$url" || echo "curl exit $? for $name"
      if [ "$(stat -c %s "$part")" -eq "$size" ]; then ok=1; break; fi
      sleep $((attempt * 5))
    done
    if [ "$ok" != 1 ]; then
      echo "FATAL: could not complete $rep/$name after $MAX_ATTEMPTS attempts" >&2
      exit 1
    fi
    if ! python3 -I "$TOOL" validate "$part" "$size" "$slices" "$off0"; then
      echo "FATAL: layout validation failed for $rep/$name; removing partial file" >&2
      rm -f "$part"
      exit 1
    fi
    actual="$(sha256sum "$part" | cut -d' ' -f1)"
    if [ "$sha" != "-" ] && [ "$actual" != "$sha" ]; then
      echo "FATAL: sha256 mismatch for $rep/$name: $actual != $sha" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$out"
    printf '%s  %s\n' "$actual" "$name" > "$out.sha256"
    echo "file_ok $rep/$name bytes=$size sha256=$actual pinned=$([ "$sha" = "-" ] && echo no || echo yes)"
  fi
  # Re-validate cached files too (cheap: IFD walk + optional pinned digest).
  python3 -I "$TOOL" validate "$out" "$size" "$slices" "$off0"
  if [ "$sha" != "-" ]; then
    printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status || {
      echo "FATAL: cached sha256 mismatch for $rep/$name" >&2; exit 1; }
  fi
  n_done+=1
done 3< "$SELECTION"

if [ "$n_total" -eq 0 ] || [ "$n_done" -ne "$n_total" ]; then
  echo "FATAL: completed $n_done of $n_total selected files" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_done"
