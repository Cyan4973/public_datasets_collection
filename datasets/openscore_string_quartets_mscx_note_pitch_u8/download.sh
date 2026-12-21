#!/usr/bin/env bash
# Fetch the pinned OpenScore String Quartets score files (and license/metadata
# documents) from raw.githubusercontent.com at commit 2614b0b2.
#   .mscx (uncompressed XML upstream) is requested with Accept-Encoding: gzip and
#         stored gzip-compressed as sq<id>.mscx.gz (about 33x smaller on disk);
#   .mscz (MuseScore zip) is stored as-is.
# Every file is checked against its pinned size and git blob SHA-1 (the
# content address in the commit tree) after decoding the transport gzip, and the
# main score must be museScore XML. Validated files are skipped on re-runs.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openscore_string_quartets_mscx_note_pitch_u8"
COMMIT="2614b0b2958dd1ce3f52e172a43e5f4d0e29570f"
RAW_BASE="https://raw.githubusercontent.com/OpenScore/StringQuartets/$COMMIT"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINS="$RECIPE_DIR/scores_pinned.tsv"
PY="$RECIPE_DIR/scripts/oss_pitch.py"
UA="openzl-public-datasets-openscore-quartets/1.0"

mkdir -p "$DL/scores" "$DL/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

python3 -I "$PY" selftest

# ---- license and metadata documents (pinned by SHA-256)
fetch_meta() {
  local rel="$1" out="$2" sha="$3"
  if [ ! -s "$out" ] || ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    rm -f "$out.part"
    curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
      --max-time 120 --max-filesize 2000000 --user-agent "$UA" \
      --output "$out.part" "$RAW_BASE/$rel"
    mv "$out.part" "$out"
  fi
  printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status || { echo "FATAL: sha256 mismatch for $rel" >&2; exit 1; }
}
fetch_meta "LICENSE.txt" "$DL/meta/LICENSE.txt" a2010f343487d3f7618affe54f789f5487602331c0a8d03f49e9a7c547cf0499
fetch_meta "README.md" "$DL/meta/README.md" 34943a749e2db72928e3982a7667f4ba1401a600f879759aedcc9a4f0954cb17
fetch_meta "data/scores.tsv" "$DL/meta/scores.tsv" 496bbec6bd3e09e56472a5dd3261992a97c6766f942bcbb6dcb9c8bd82b74fcb
fetch_meta "data/composers.tsv" "$DL/meta/composers.tsv" 05fd3da25a21bc6b0da6f10f9ad31286b1c52111b302952a11f49a0e6ea15068
grep -q "CC0 1.0 Universal" "$DL/meta/LICENSE.txt" || { echo "FATAL: LICENSE.txt is not CC0 1.0" >&2; exit 1; }
grep -q "released under Creative Commons Zero (CC0)" "$DL/meta/README.md" || { echo "FATAL: README lacks CC0 statement" >&2; exit 1; }
echo "license_ok=1 spdx=CC0-1.0"

# ---- score files
INVENTORY="$DL/inventory.tsv"
TMP_INV="$DL/inventory.tsv.part"
printf 'score_id\tlocal_file\tstored_bytes\tstored_sha256\tsource_bytes\tsource_sha256\n' > "$TMP_INV"

# score_id, format, url-quoted path (stdlib quoting only, no network in Python)
mapfile -t ENTRIES < <(python3 -I - "$PINS" <<'PY'
import csv, sys, urllib.parse
for r in csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t"):
    print(r["score_id"], r["format"], urllib.parse.quote(r["path"]), sep="\t")
PY
)
echo "pinned_files=${#ENTRIES[@]}"
[ "${#ENTRIES[@]}" -gt 0 ] || { echo "FATAL: empty pin list" >&2; exit 1; }

n=0; fetched=0; cached=0
for entry in "${ENTRIES[@]}"; do
  IFS=$'\t' read -r sid fmt qpath <<<"$entry"
  n=$((n + 1))
  if [ "$fmt" = "mscx" ]; then out="$DL/scores/sq$sid.mscx.gz"; else out="$DL/scores/sq$sid.mscz"; fi
  if [ -s "$out" ] && line="$(python3 -I "$PY" validate-file --pins "$PINS" --downloads "$DL" --score-id "$sid" 2>/dev/null)"; then
    cached=$((cached + 1))
    printf '%s\n' "$line" >> "$TMP_INV"
    continue
  fi
  ok=0
  for attempt in 1 2 3; do
    rm -f "$out.part"
    if [ "$fmt" = "mscx" ]; then
      curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --header "Accept-Encoding: gzip" --output "$out.part" "$RAW_BASE/$qpath" || continue
      # if the server ignored Accept-Encoding, compress locally (deterministic, no name/time)
      if [ "$(head -c 2 "$out.part" | od -An -tx1 | tr -d ' \n')" != "1f8b" ]; then
        gzip -n -6 -c "$out.part" > "$out.part.gz" && mv "$out.part.gz" "$out.part"
      fi
    else
      curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --output "$out.part" "$RAW_BASE/$qpath" || continue
    fi
    mv "$out.part" "$out"
    if line="$(python3 -I "$PY" validate-file --pins "$PINS" --downloads "$DL" --score-id "$sid")"; then
      ok=1; break
    fi
    echo "WARN: validation failed for sq$sid (attempt $attempt)" >&2
    rm -f "$out"
  done
  [ "$ok" = 1 ] || { echo "FATAL: could not fetch a valid sq$sid.$fmt" >&2; exit 1; }
  fetched=$((fetched + 1))
  printf '%s\n' "$line" >> "$TMP_INV"
  if [ $((n % 20)) -eq 0 ]; then echo "progress $n/${#ENTRIES[@]} fetched=$fetched cached=$cached"; fi
done
mv "$TMP_INV" "$INVENTORY"

# reject strays (e.g. files from an older pin list)
stray="$(python3 -I - "$PINS" "$DL/scores" <<'PY'
import csv, sys, os
pins = {(f"sq{r['score_id']}.mscx.gz" if r["format"] == "mscx" else f"sq{r['score_id']}.mscz")
        for r in csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t")}
print("\n".join(sorted(set(os.listdir(sys.argv[2])) - pins)))
PY
)"
if [ -n "$stray" ]; then echo "FATAL: unexpected files in downloads/scores: $stray" >&2; exit 1; fi

stored_total="$(awk -F'\t' 'NR>1{s+=$3} END{print s+0}' "$INVENTORY")"
echo "files=$n fetched=$fetched cached=$cached stored_bytes=$stored_total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
