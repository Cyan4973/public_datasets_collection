#!/usr/bin/env bash
# Download the pinned ISIS SANS2D raw run files (ISIS NeXus / HDF5) for
# isis_sans2d_neutron_event_pixel_id_u32.
#
# * scripts/pins.tsv (written by discover.sh) lists 72 investigations (RB
#   numbers) with up to 3 ranked candidate runs each: ICAT datafile id, file
#   name and exact size.
# * For each investigation the rank-0 run is fetched first. A file that
#   arrives complete but is semantically inadmissible (no event-mode
#   detector_1 data, not the 122,880-spectrum lattice, < 200,000 events,
#   total_counts mismatch, ...) is deleted, recorded under rejected/, and the
#   next rank is tried. Transport failures never trigger a fallback; they
#   fail the script, and a re-run resumes.
# * Access: an anonymous ICAT session (POST plugin "anon", empty credentials;
#   no account or token) is refreshed before every file, then the ISIS data
#   server (IDS) getData endpoint streams the file. IDS accepts only
#   open-ended "bytes=N-" ranges, which is exactly what curl -C - sends.
#   Transfers are stall-bounded (--speed-limit/--speed-time), never --max-time.
# * Every kept file is checked against its pinned size, the HDF5 signature,
#   and the full event_id decode (scripts/sans2d.py check-file).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="isis_sans2d_neutron_event_pixel_id_u32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RUNS="$DOWNLOAD_DIR/runs"
REJ="$DOWNLOAD_DIR/rejected"
OK="$DOWNLOAD_DIR/ok"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/sans2d.py"
UA="openzl-public-datasets-acquisition/1.0"
ICAT="https://icat.isis.stfc.ac.uk/icat"
IDS="https://isisicatds.stfc.ac.uk/ids"
POLICY_URL="https://www.isis.stfc.ac.uk/Pages/Data-Policy.aspx"

mkdir -p "$RUNS" "$REJ" "$OK" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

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
  local attempt rc code have sid clen forbidden=0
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
    # --fail keeps HTTP error bodies out of the .part file. IDS answers an
    # open-ended range with 206 but no Content-Range header (so curl -C -
    # refuses it); the 206 is accepted only if Content-Length equals the
    # number of missing bytes, then the chunk is appended.
    code="$(curl --fail --location --silent --show-error "${range[@]}" \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --dump-header "$hdr" --write-out '%{http_code}' --output "$chunk" \
      "$IDS/getData?sessionId=$sid&datafileIds=$id")" || rc=$?
    clen="$(tr -d '\r' < "$hdr" 2>/dev/null | awk 'tolower($1)=="content-length:"{v=$2} END{print v+0}')"
    case "$code" in
      200)
        if (( clen == size )); then
          mv "$chunk" "$part"  # full body from byte 0 (range ignored or fresh start)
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
    if (( $(file_size "$part") > 0 )) && head -c 8 "$part" | cmp -s - <(printf '\x89HDF\r\n\x1a\n'); then
      :
    elif [[ -f "$part" ]]; then
      echo "  $name: payload does not start with the HDF5 signature (error body?); discarding"
      rm -f "$part"
    fi
    (( $(file_size "$part") == size )) && continue
    sleep $(( attempt < 5 ? attempt * 20 : 120 ))
  done
  echo "ERROR: $name (datafile $id) did not complete after retries" >&2
  return 1
}

# 2. Runs: first admissible rank per investigation.
mapfile -t PINS < <(python3 -I -B "$PY" pins)
echo "pinned candidates: ${#PINS[@]}"
accepted=0
declare -A done_inv=()
for line in "${PINS[@]}"; do
  read -r inv rank id name size <<<"$line"
  [[ -n "${done_inv[$inv]:-}" ]] && continue
  if [[ -f "$REJ/$name.reason" ]]; then
    echo "$inv rank $rank $name: previously rejected ($(cat "$REJ/$name.reason"))"
    continue
  fi
  if [[ -f "$OK/$name.ok" && "$(file_size "$RUNS/$name")" == "$size" ]]; then
    echo "$inv rank $rank $name: present and validated"
    done_inv[$inv]=1
    accepted=$((accepted + 1))
    continue
  fi
  if [[ ! -f "$RUNS/$name" ]]; then
    echo "[$(date -Is)] $inv rank $rank: fetching $name ($size bytes, datafile $id)"
    rc=0
    fetch "$id" "$name" "$size" || rc=$?
    if (( rc == 4 )); then
      echo "HTTP 403/404 from IDS" > "$REJ/$name.reason"
      continue
    fi
    (( rc == 0 )) || exit 1
  fi
  rc=0
  msg="$(python3 -I -B "$PY" check-file "$RUNS/$name" "$size")" || rc=$?
  echo "  $msg"
  if (( rc == 0 )); then
    sha256sum "$RUNS/$name" | awk -v n="$name" '{print n "\t" $1}' > "$OK/$name.ok"
    done_inv[$inv]=1
    accepted=$((accepted + 1))
  elif (( rc == 3 )); then
    printf '%s\n' "${msg#REJECT }" > "$REJ/$name.reason"
    rm -f "$RUNS/$name"
  else
    echo "ERROR: $name failed payload validation (rc=$rc); deleting so a re-run refetches it" >&2
    rm -f "$RUNS/$name"
    exit 1
  fi
done

n_inv="$(printf '%s\n' "${PINS[@]}" | awk '{print $1}' | sort -u | wc -l)"
echo "[$(date -Is)] investigations with an admissible run: $accepted / $n_inv"
echo "bytes kept: $(du -sb "$RUNS" | awk '{print $1}')"
if (( accepted < 20 )); then
  echo "ERROR: fewer than 20 admissible runs" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
