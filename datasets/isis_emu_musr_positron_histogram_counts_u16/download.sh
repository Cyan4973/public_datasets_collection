#!/usr/bin/env bash
# Download the pinned ISIS EMU raw run files (muon NeXus v2 / HDF5) for
# isis_emu_musr_positron_histogram_counts_u16.
#
# * scripts/pins.tsv (written by discover.sh) lists all 187 released EMU
#   investigations (RB number + visit) with up to 12 candidate runs each,
#   ranked by file size (largest = highest statistics first): ICAT datafile
#   id, file name, run number and exact size.
# * Per investigation, candidates are tried in rank order until 2 runs are
#   admissible. A candidate whose run number is within 2 of an already kept
#   run of the same investigation is skipped without download (avoids
#   near-duplicate repeat runs). A file that arrives complete but is
#   inadmissible (not [1, 96, 2048] single-period, not the 16 ns bin lattice,
#   max count < 1024, any count outside 0..65535, no muon-decay profile, HDF4,
#   ...) is deleted, its reason recorded under rejected/, and the next rank is
#   tried. Transport failures never trigger a fallback; they fail the script
#   and a re-run resumes.
# * Access: an anonymous ICAT session (POST plugin "anon", empty credentials;
#   no account or token) is opened before every file, then the ISIS data
#   server (IDS) getData endpoint streams it. IDS accepts only open-ended
#   "bytes=N-" ranges and answers them with 206 without Content-Range, so the
#   resume is done by hand (never "bytes=0-0", which IDS rejects with 400).
#   Transfers are stall-bounded (--speed-limit/--speed-time), never --max-time.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="isis_emu_musr_positron_histogram_counts_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RUNS="$DOWNLOAD_DIR/runs"
REJ="$DOWNLOAD_DIR/rejected"
OK="$DOWNLOAD_DIR/ok"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/emu.py"
UA="openzl-public-datasets-acquisition/1.0"
ICAT="https://icat.isis.stfc.ac.uk/icat"
IDS="https://isisicatds.stfc.ac.uk/ids"
POLICY_URL="https://www.isis.stfc.ac.uk/Pages/Data-Policy.aspx"
PER_INV=2
RUN_GAP=3

mkdir -p "$RUNS" "$REJ" "$OK" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

python3 -I -B "$PY" selftest

# 1. Licence evidence: ISIS data policy (3.4.2: CC-BY after the 3-year embargo).
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 \
  --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/isis_data_policy.html.part" "$POLICY_URL"
mv "$DOWNLOAD_DIR/isis_data_policy.html.part" "$DOWNLOAD_DIR/isis_data_policy.html"
python3 -I -B "$PY" check-license "$DOWNLOAD_DIR/isis_data_policy.html"

new_session() {
  local attempt sid
  for attempt in 1 2 3 4 5 6; do
    sid="$(curl --fail --silent --show-error --max-time 120 --user-agent "$UA" -X POST "$ICAT/session" \
      --data-urlencode 'json={"plugin":"anon","credentials":[]}' 2>/dev/null \
      | python3 -I -B -c 'import sys, json; print(json.load(sys.stdin)["sessionId"])' 2>/dev/null)" || sid=""
    if [[ "$sid" =~ ^[0-9a-f-]{36}$ ]]; then
      printf '%s' "$sid"
      return 0
    fi
    sleep $((attempt * 15))
  done
  echo "ERROR: could not open an anonymous ICAT session" >&2
  return 1
}

# fetch ID NAME SIZE -> 0 complete file at $RUNS/NAME, 4 not publicly served (403/404)
fetch() {
  local id="$1" name="$2" size="$3"
  local part="$RUNS/$name.part" chunk="$RUNS/$name.chunk" hdr="$RUNS/$name.hdr"
  local attempt rc code have sid clen forbidden=0 magic
  local -a range
  for attempt in $(seq 1 8); do
    have="$(file_size "$part")"
    if (( have > size )); then
      echo "  $name: partial file larger than pinned size; restarting"
      rm -f "$part"
      have=0
    fi
    if (( have == size )); then
      mv "$part" "$RUNS/$name"
      return 0
    fi
    sid="$(new_session)" || return 1
    [[ -n "$sid" ]] || return 1
    rm -f "$chunk" "$hdr"
    range=()
    (( have > 0 )) && range=(--header "Range: bytes=$have-")
    rc=0
    # --fail keeps HTTP error bodies out of the .part file. A 206 is accepted
    # only if Content-Length equals the number of missing bytes.
    code="$(curl --fail --location --silent --show-error "${range[@]}" \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --dump-header "$hdr" --write-out '%{http_code}' --output "$chunk" \
      "$IDS/getData?sessionId=$sid&datafileIds=$id")" || rc=$?
    clen="$(tr -d '\r' < "$hdr" 2>/dev/null | awk 'tolower($1)=="content-length:"{v=$2} END{print v+0}')"
    case "$code" in
      200)
        if (( clen == size )); then
          mv "$chunk" "$part"
        else
          echo "  $name: HTTP 200 with Content-Length $clen != $size; discarding"
        fi ;;
      206)
        if (( have > 0 && clen == size - have )); then
          cat "$chunk" >> "$part"
        else
          echo "  $name: HTTP 206 with Content-Length $clen, expected $((size - have)); discarding"
        fi ;;
      403|404)
        forbidden=$((forbidden + 1))
        echo "  $name: IDS answered HTTP $code with a fresh session ($forbidden)"
        if (( forbidden >= 2 )); then
          echo "  $name: not publicly served"
          rm -f "$part" "$chunk" "$hdr"
          return 4
        fi ;;
      400|416)
        echo "  $name: HTTP $code on resume; restarting from zero"
        rm -f "$part" ;;
      *) ;;
    esac
    rm -f "$chunk" "$hdr"
    (( rc == 0 )) || echo "  $name: curl rc=$rc http=$code at $(file_size "$part")/$size bytes"
    if [[ -f "$part" ]]; then
      magic="$(head -c 8 "$part" | od -An -tx1 | tr -d ' \n')"
      # HDF5 signature, or the HDF4 magic (kept so check-file records a reject)
      if [[ "$magic" != "894844460d0a1a0a" && "$magic" != 0e031301* ]]; then
        echo "  $name: payload is neither HDF5 nor HDF4 (error body?); discarding"
        rm -f "$part"
      fi
    fi
    (( $(file_size "$part") == size )) && continue
    sleep $(( attempt < 5 ? attempt * 20 : 120 ))
  done
  echo "ERROR: $name (datafile $id) did not complete after retries" >&2
  return 1
}

# 2. Runs: first PER_INV admissible, separated ranks per investigation.
mapfile -t PINS < <(python3 -I -B "$PY" pins)
echo "pinned candidates: ${#PINS[@]}"
accepted=0
fetched=0
declare -A n_inv=()
declare -A runs_inv=()
for line in "${PINS[@]}"; do
  read -r inv rank id name size run <<<"$line"
  (( ${n_inv[$inv]:-0} >= PER_INV )) && continue
  close=0
  for r in ${runs_inv[$inv]:-}; do
    (( run - r < RUN_GAP && r - run < RUN_GAP )) && close=1
  done
  if (( close )); then
    echo "$inv rank $rank $name: within $((RUN_GAP - 1)) runs of a kept run; skipped"
    continue
  fi
  if [[ -f "$REJ/$name.reason" ]]; then
    echo "$inv rank $rank $name: previously rejected ($(cat "$REJ/$name.reason"))"
    continue
  fi
  keep=0
  if [[ -f "$OK/$name.ok" && "$(file_size "$RUNS/$name")" == "$size" ]]; then
    echo "$inv rank $rank $name: present and validated"
    keep=1
  else
    if [[ ! -f "$RUNS/$name" ]]; then
      echo "[$(date -Is)] $inv rank $rank: fetching $name ($size bytes, datafile $id)"
      rc=0
      fetch "$id" "$name" "$size" || rc=$?
      if (( rc == 4 )); then
        echo "HTTP 403/404 from IDS" > "$REJ/$name.reason"
        continue
      fi
      (( rc == 0 )) || exit 1
      fetched=$((fetched + 1))
    fi
    rc=0
    msg="$(python3 -I -B "$PY" check-file "$RUNS/$name" "$size")" || rc=$?
    echo "  $msg"
    if (( rc == 0 )); then
      sha256sum "$RUNS/$name" | awk -v n="$name" '{print n "\t" $1}' > "$OK/$name.ok"
      keep=1
    elif (( rc == 3 )); then
      printf '%s\n' "${msg#REJECT }" > "$REJ/$name.reason"
      rm -f "$RUNS/$name"
    else
      echo "ERROR: $name failed payload validation (rc=$rc); deleting so a re-run refetches it" >&2
      rm -f "$RUNS/$name"
      exit 1
    fi
  fi
  if (( keep )); then
    n_inv[$inv]=$(( ${n_inv[$inv]:-0} + 1 ))
    runs_inv[$inv]="${runs_inv[$inv]:-} $run"
    accepted=$((accepted + 1))
  fi
done

n_total="$(printf '%s\n' "${PINS[@]}" | awk '{print $1}' | sort -u | wc -l)"
echo "[$(date -Is)] admissible runs kept: $accepted from $n_total investigations (fetched this pass: $fetched)"
echo "investigations with $PER_INV runs: $(for k in "${!n_inv[@]}"; do (( n_inv[$k] >= PER_INV )) && echo "$k"; done | wc -l)"
echo "rejected candidates: $(ls "$REJ" | wc -l)"
echo "bytes kept: $(du -sb "$RUNS" | awk '{print $1}')"
if (( accepted < 100 )); then
  echo "ERROR: fewer than 100 admissible runs" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
