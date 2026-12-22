#!/usr/bin/env bash
# Fetch, from the public OpenNeuro S3 bucket (anonymous HTTPS), the CC0
# dataset description + LICENSE of ds004230 v3.0.0, the 32 PET JSON sidecars
# (size + MD5 pinned), and for each of the 32 dynamic PET NIfTI files only the
# gzip PREFIX needed to decompress through frame index 9 (the 10th of 33
# frames; frames are the slowest NIfTI axis).
#
# Prefix policy (deterministic): byte range 0..48MiB-1, then 8 MiB steps,
# stopping at the first step whose prefix decompresses to at least
# 352 + 10*4,440,000*4 = 177,600,352 bytes (or at the object end). Every range
# request carries If-Match: "<pinned ETag>", so S3 answers 412 instead of
# serving bytes from a changed object; each chunk must return HTTP 206 with
# exactly the requested length. If a prefix ever reaches the object end, the
# whole-object MD5 is also checked. Re-runs resume from complete chunks.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="openneuro_ds004230_ps13_mct_pet_frame_activity_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://s3.amazonaws.com/openneuro.org"
SELECTION="$RECIPE_DIR/selection.tsv"
EXPECTED_SELECTION_SHA256="b602109aaaaa24d19424834f985992f8c92fa8ad513a54fcc3216fd4ac0d4728"
EXPECTED_SESSIONS=32
FIRST_CHUNK=$((48 * 1024 * 1024))
STEP_CHUNK=$((8 * 1024 * 1024))
UA="openzl-public-datasets/1.0 (ds004230-pet-frame)"
PY="python3 -I $RECIPE_DIR/scripts/pet_frame.py"

mkdir -p "$DOWNLOAD_DIR/pet" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

actual_selection_sha="$(sha256sum "$SELECTION" | awk '{print $1}')"
if [[ "$actual_selection_sha" != "$EXPECTED_SELECTION_SHA256" ]]; then
  echo "FATAL: selection.tsv sha256 $actual_selection_sha != pinned $EXPECTED_SELECTION_SHA256" >&2
  exit 1
fi

small_get() {  # url output max_bytes
  curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
    --max-time 120 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# Liveness: one-byte range GET on the first pinned NIfTI object.
first_key="$(awk -F'\t' 'NR==2{print $2}' "$SELECTION")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE_URL/$first_key"
echo "liveness_ok key=$first_key"

# 1. License evidence: dataset_description.json (License == CC0) and LICENSE (CC0 1.0 text).
small_get "$BASE_URL/ds004230/dataset_description.json" "$DOWNLOAD_DIR/dataset_description.json" 100000
small_get "$BASE_URL/ds004230/LICENSE" "$DOWNLOAD_DIR/LICENSE" 100000
python3 -I - "$DOWNLOAD_DIR/dataset_description.json" "$DOWNLOAD_DIR/LICENSE" <<'PY'
import hashlib, json, sys
from pathlib import Path
raw = Path(sys.argv[1]).read_bytes()
d = json.loads(raw)
if d.get("License") != "CC0":
    raise SystemExit(f"FATAL: expected License=CC0, found {d.get('License')!r}")
if "[11C]PS13" not in d.get("Name", ""):
    raise SystemExit(f"FATAL: unexpected dataset name {d.get('Name')!r}")
if d.get("DatasetDOI") != "doi:10.18112/openneuro.ds004230.v3.0.0":
    print(f"WARNING: DatasetDOI is {d.get('DatasetDOI')!r} (recipe pinned v3.0.0; payload objects remain pinned by ETag)")
lic = Path(sys.argv[2]).read_text(encoding="utf-8", errors="replace")
if "CC0 1.0 Universal" not in lic:
    raise SystemExit("FATAL: LICENSE file does not contain the CC0 1.0 Universal text")
print(f"license={d['License']} doi={d.get('DatasetDOI')} description_sha256={hashlib.sha256(raw).hexdigest()}")
PY

# 2. Sidecars (complete, size + MD5) and NIfTI prefixes.
sessions=0
prefix_total=0
: > "$DOWNLOAD_DIR/prefixes.tsv.part"
while IFS=$'\t' read -r session nkey nbytes nmd5 jkey jbytes jmd5; do
  [[ "$session" == "session" ]] && continue
  [[ -n "$session" ]] || continue
  [[ "$nkey" == ds004230/sub-PS*/ses-*/pet/*_pet.nii.gz ]] || { echo "FATAL: unexpected key $nkey" >&2; exit 1; }

  side="$DOWNLOAD_DIR/pet/${session}_pet.json"
  if [[ ! -f "$side" || "$(stat -c %s "$side")" != "$jbytes" || "$(md5sum "$side" | awk '{print $1}')" != "$jmd5" ]]; then
    small_get "$BASE_URL/$jkey" "$side" 1000000
    if [[ "$(stat -c %s "$side")" != "$jbytes" || "$(md5sum "$side" | awk '{print $1}')" != "$jmd5" ]]; then
      echo "FATAL: sidecar $jkey size/md5 mismatch" >&2; exit 1
    fi
  fi

  final="$DOWNLOAD_DIR/pet/${session}_pet.prefix.nii.gz"
  part="$final.part"
  chunk="$final.chunk"
  if [[ -f "$final" ]] && $PY prefix-status --file "$final" > /dev/null; then
    echo "reuse $session prefix_bytes=$(stat -c %s "$final")"
  else
    [[ -f "$final" ]] && mv "$final" "$part"
    touch "$part"
    have="$(stat -c %s "$part")"
    # Keep only complete chunks (48 MiB, then 8 MiB steps, or the object end).
    if (( have != nbytes )) && (( have > 0 )) && \
       { (( have < FIRST_CHUNK )) || (( (have - FIRST_CHUNK) % STEP_CHUNK != 0 )); }; then
      echo "discarding misaligned partial prefix $part ($have bytes)"
      : > "$part"; have=0
    fi
    while :; do
      if (( have >= FIRST_CHUNK || have == nbytes )) && (( have > 0 )); then
        status="$($PY prefix-status --file "$part")" && rc=0 || rc=$?
        if (( rc == 0 )); then
          echo "prefix_ok $session $status"
          break
        fi
        if (( rc != 3 )); then echo "FATAL: $session prefix invalid: $status" >&2; exit 1; fi
        if (( have == nbytes )); then echo "FATAL: $session whole object does not reach frame 9: $status" >&2; exit 1; fi
      fi
      if (( have == 0 )); then want=$FIRST_CHUNK; else want=$STEP_CHUNK; fi
      (( have + want > nbytes )) && want=$((nbytes - have))
      last=$((have + want - 1))
      code="$(curl --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --header "If-Match: \"$nmd5\"" --range "$have-$last" \
        --write-out '%{http_code}' --output "$chunk" "$BASE_URL/$nkey")" || code="curl_error"
      got="$(stat -c %s "$chunk" 2>/dev/null || echo 0)"
      if [[ "$code" != "206" || "$got" != "$want" ]]; then
        rm -f "$chunk"
        echo "FATAL: $nkey range $have-$last returned http=$code bytes=$got (want 206/$want; 412 means the object changed)" >&2
        exit 1
      fi
      cat "$chunk" >> "$part"
      rm -f "$chunk"
      have=$((have + want))
    done
    if (( have == nbytes )) && [[ "$(md5sum "$part" | awk '{print $1}')" != "$nmd5" ]]; then
      echo "FATAL: $nkey complete object md5 mismatch" >&2; exit 1
    fi
    mv "$part" "$final"
  fi
  pbytes="$(stat -c %s "$final")"
  printf '%s\t%s\t%s\n' "$session" "$pbytes" "$(sha256sum "$final" | awk '{print $1}')" >> "$DOWNLOAD_DIR/prefixes.tsv.part"
  sessions=$((sessions + 1))
  prefix_total=$((prefix_total + pbytes))
  echo "progress sessions=$sessions prefix_bytes_total=$prefix_total"
done < "$SELECTION"
mv "$DOWNLOAD_DIR/prefixes.tsv.part" "$DOWNLOAD_DIR/prefixes.tsv"

if (( sessions != EXPECTED_SESSIONS )); then
  echo "FATAL: realized $sessions sessions, expected $EXPECTED_SESSIONS" >&2; exit 1
fi

# 3. Semantic validation: sidecar frame table, NIfTI header, finite non-constant frame 9.
$PY check-downloads --selection "$SELECTION" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done sessions=$sessions prefix_bytes_total=$prefix_total"
