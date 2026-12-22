#!/usr/bin/env bash
# Download, for every pinned OpenNeuro ds003397 (Monash DaCRA fPET-fMRI) raw
# Siemens Biograph mMR listmode acquisition:
#   * listmode.dcm (~95 KB, embedded PETLINK Interfile header) and the BIDS
#     listmode.json sidecar (absent upstream for sub-11), MD5-checked against
#     their pinned S3 ETags and semantically validated (Biograph_mMR, FDG,
#     PET_LISTMODE, 32-bit PETLINK words, span-1 344x252x4084 bin space,
#     word count x 4 == pinned .bf size);
#   * ONE fixed byte window of the listmode.bf file: bytes
#     [4 GiB, 4 GiB + 16 MiB), identical for all 15 acquisitions. The .bf
#     files are 11.8-25.3 GB and are never fetched whole.
# Window requests carry If-Match with the pinned multipart ETag (so a changed
# upstream object fails with 412 instead of silently mixing versions), must
# answer 206 with Content-Range "bytes A-B/<pinned size>", and resume by
# re-requesting only the missing tail. Each completed window is checked
# (scripts/mmr_lm.py check-window): >= 3.9 M event words, every bin address
# < 344*252*4084, prompt fraction in [0.55, 0.90], strictly increasing ms tags.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="openneuro_mmr_fdg_fpet_listmode_event_word_u32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META="$DOWNLOAD_DIR/meta"
WINS="$DOWNLOAD_DIR/windows"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/mmr_lm.py"
UA="openzl-public-datasets-acquisition/1.0"
BASE="https://s3.amazonaws.com/openneuro.org"
DS="ds003397"

mkdir -p "$META" "$WINS" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

read -r OFFSET LENGTH < <(python3 -I -B "$PY" window)
echo "window: offset=$OFFSET length=$LENGTH"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

# small_get URL OUT SIZE MD5 : whole small object, size + MD5(=single-part ETag) checked
small_get() {
  local url="$1" out="$2" size="$3" md5="$4" attempt
  if [[ -f "$out" && "$(file_size "$out")" == "$size" ]] && [[ "$(md5sum "$out" | cut -d' ' -f1)" == "$md5" ]]; then
    return 0
  fi
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"
    if curl --fail --silent --show-error --location --max-time 300 --max-filesize 5000000 \
         --user-agent "$UA" --output "$out.part" "$url"; then
      if [[ "$(file_size "$out.part")" == "$size" && "$(md5sum "$out.part" | cut -d' ' -f1)" == "$md5" ]]; then
        mv "$out.part" "$out"
        return 0
      fi
      echo "  $(basename "$out"): size/MD5 mismatch (got $(file_size "$out.part") bytes); retrying"
    fi
    sleep $((attempt * 10))
  done
  rm -f "$out.part"
  echo "ERROR: could not fetch $url with pinned size $size and MD5 $md5" >&2
  return 1
}

# window_get URL OUT BF_SIZE ETAG : bytes [OFFSET, OFFSET+LENGTH) of the object
window_get() {
  local url="$1" out="$2" bf_size="$3" etag="$4"
  local part="$out.part" chunk="$out.chunk" hdr="$out.hdr"
  local attempt have start end code rc crange want
  for attempt in $(seq 1 10); do
    have="$(file_size "$part")"
    if (( have > LENGTH )); then
      echo "  $(basename "$out"): partial larger than window; restarting"
      rm -f "$part"; have=0
    fi
    if (( have == LENGTH )); then
      mv "$part" "$out"
      return 0
    fi
    start=$((OFFSET + have)); end=$((OFFSET + LENGTH - 1))
    rm -f "$chunk" "$hdr"
    rc=0
    code="$(curl --fail --location --silent --show-error \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((LENGTH + 1)) --user-agent "$UA" \
      --header "If-Match: \"$etag\"" --range "$start-$end" \
      --dump-header "$hdr" --write-out '%{http_code}' --output "$chunk" "$url")" || rc=$?
    want="bytes $start-$end/$bf_size"
    crange="$(tr -d '\r' < "$hdr" 2>/dev/null | awk 'tolower($1)=="content-range:"{$1=""; sub(/^ /,""); v=$0} END{print v}')"
    if [[ "$code" == "206" && "$crange" == "$want" ]]; then
      # a cut transfer leaves a valid prefix of the requested range: keep it
      cat "$chunk" >> "$part"
    elif [[ "$code" == "412" ]]; then
      echo "ERROR: $url no longer matches pinned ETag $etag (HTTP 412)" >&2
      rm -f "$chunk" "$hdr"
      return 1
    else
      echo "  $(basename "$out"): http=$code content-range='$crange' (want '$want'); discarding chunk"
    fi
    rm -f "$chunk" "$hdr"
    (( rc == 0 )) || echo "  $(basename "$out"): curl rc=$rc at $(file_size "$part")/$LENGTH bytes"
    (( $(file_size "$part") == LENGTH )) && continue
    sleep $(( attempt < 5 ? attempt * 15 : 120 ))
  done
  echo "ERROR: window of $url did not complete" >&2
  return 1
}

# 1. Licence evidence.
small_get "$BASE/$DS/dataset_description.json" "$META/dataset_description.json" 2717 0517e5f5eb3eddb562b1d99d70704645
python3 -I -B "$PY" check-license "$META/dataset_description.json"

# 2. Per acquisition: headers, then the window.
mapfile -t PINS < <(python3 -I -B "$PY" pins)
echo "pinned acquisitions: ${#PINS[@]}"
ok=0
for line in "${PINS[@]}"; do
  read -r subj bf_size bf_etag dcm_size dcm_md5 json_size json_md5 <<<"$line"
  stem="${subj}_run-001_listmode"
  key="$DS/sourcedata/$subj/pet/$stem"
  echo "[$(date -Is)] $subj"
  small_get "$BASE/$key.dcm" "$META/$stem.dcm" "$dcm_size" "$dcm_md5"
  jarg=()
  if [[ "$json_size" != "0" ]]; then
    small_get "$BASE/$key.json" "$META/$stem.json" "$json_size" "$json_md5"
    jarg=("$META/$stem.json")
  fi
  python3 -I -B "$PY" check-header "$META/$stem.dcm" "$bf_size" ${jarg[@]+"${jarg[@]}"}

  win="$WINS/$stem.off$OFFSET.len$LENGTH.bin"
  if [[ -f "$win.ok" && "$(file_size "$win")" == "$LENGTH" ]]; then
    echo "  window present and validated"
    ok=$((ok + 1))
    continue
  fi
  if [[ ! -f "$win" ]]; then
    window_get "$BASE/$key.bf" "$win" "$bf_size" "$bf_etag"
  fi
  rc=0
  msg="$(python3 -I -B "$PY" check-window "$win")" || rc=$?
  echo "  $msg"
  if (( rc != 0 )); then
    echo "ERROR: $subj window failed semantic validation; deleting it" >&2
    rm -f "$win"
    exit 1
  fi
  sha256sum "$win" | awk '{print $1}' > "$win.ok"
  ok=$((ok + 1))
done

echo "[$(date -Is)] validated windows: $ok / ${#PINS[@]}"
if (( ok != ${#PINS[@]} )); then
  echo "ERROR: not every pinned acquisition produced a valid window" >&2
  exit 1
fi
echo "bytes kept: $(du -sb "$DOWNLOAD_DIR" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
