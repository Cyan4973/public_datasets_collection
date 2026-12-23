#!/usr/bin/env bash
# Download the 31 usable per-experiment SINUMERIK Edge high-frequency traces
# (Data/Dataset/<part>/<EXP>/processed_data/<EXP>_hfdata.csv, raw deflate) of
# KIT RADAR dataset doi:10.35097/hvvwn1kfwf7qt48z by HTTP byte range, never the
# 44.6 GB BagIt tar whole.
#
# The RADAR content URL serves one uncompressed tar.  Its member
# data/dataset/Data.zip starts at tar offset 17920.  Fetched resources:
#   * the dataset landing page (must still state "CC BY 4.0" for the dataset)
#   * tar bytes 0..17919 (sha256-pinned): tar headers, readme.txt and the
#     RADAR descriptive metadata XML whose <controlledRights> is
#     "CC BY 4.0 Attribution"; the Data.zip tar header must give the pinned size
#   * the last 64,441 bytes of Data.zip (sha256-pinned): ZIP64 central
#     directory, which must reproduce members.tsv exactly
#   * for each "keep" row of members.tsv: the bytes from the member's local
#     header to the end of its compressed data (plus slack), trimmed to
#     local header + data, fully inflated, size and CRC-32 checked against the
#     central directory, and the CSV header / first row checked for ENC_POS|1.
# The two "exclude" rows (IM-01R-A03, IM-01R-A04) carry no ENC_POS data and are
# not fetched (see README.md and probe.py).
# HEAD answers 401 and the server rate-limits with HTTP 429, so every request
# is a ranged GET with retries and a short pause.  Partial ranges resume by
# appending the missing tail.  Re-runs reuse validated members.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="kit_radar_dmc60h_sinumerik_edge_enc_pos_x_nm_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
UPSTREAM="$DOWNLOAD_DIR/upstream"
MEMBERS="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MEMBERS_TSV="$RECIPE_DIR/members.tsv"
CONTENT_URL="https://radar.kit.edu/radar-backend/archives/hvvwn1kfwf7qt48z/versions/1/content"
LANDING_URL="https://radar.kit.edu/radar/de/dataset/hvvwn1kfwf7qt48z"
TAR_HEAD_BYTES=17920
TAR_HEAD_SHA256="72dc8f515914ad08eb5ec8259f67c42f1bb5382103b6d902b7ea6fa9a7391fb5"
ZIP_BASE=17920
ZIP_SIZE=44584069153
CD_OFFSET=44584004712
CD_TAIL_SHA256="959215466936ef05374976f72d653d8e6b05ee1f05009ebe5920887491be6ae5"
SLACK=512          # local-header extra-field allowance beyond the 30-byte header + name
EXPECTED_KEEP=31
PAUSE=2
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$UPSTREAM" "$MEMBERS" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 10
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# range_get URL START END OUT: fetch tar bytes [START, END] into OUT, resuming
# a partial OUT by requesting only the missing tail; insist on exact length and
# a 206 answer (a 200 would be the whole 44.6 GB tar: --max-filesize stops it).
range_get() {
  local url="$1" start="$2" end="$3" out="$4" attempt have code chunk="$4.chunk"
  local want=$((end - start + 1))
  for attempt in $(seq 1 30); do
    have=0; [[ -f "$out" ]] && have=$(stat -c %s "$out")
    if (( have == want )); then return 0; fi
    if (( have > want )); then echo "oversized partial $out ($have > $want); restarting" >&2; rm -f "$out"; have=0; fi
    rm -f "$chunk"
    sleep "$PAUSE"
    code=$("${CURL[@]}" --range "$((start + have))-$end" --max-filesize $((want - have + 1048576)) \
           --write-out '%{http_code}' --output "$chunk" "$url") || true
    if [[ "$code" == "206" && -s "$chunk" ]]; then
      cat "$chunk" >> "$out"
    else
      echo "range attempt=$attempt code=${code:-none} range=$((start + have))-$end (resume from $have of $want)" >&2
      sleep $((attempt < 6 ? attempt * 10 : 60))
    fi
    rm -f "$chunk"
  done
  [[ -f "$out" && "$(stat -c %s "$out")" == "$want" ]] && return 0
  echo "FATAL: could not fetch range $start-$end of $url" >&2
  return 1
}

[[ "$(head -n 1 "$MEMBERS_TSV")" == $'experiment\tmember_name\tmethod\tflags\tcrc32\tcompressed_size\tuncompressed_size\tlocal_header_offset\tstatus\treason' ]] \
  || { echo "FATAL: members.tsv header changed" >&2; exit 1; }

# ------------------------------------------------------- landing page license
sleep "$PAUSE"
"${CURL[@]}" --max-time 120 --max-filesize 5000000 --output "$UPSTREAM/landing.html.part" "$LANDING_URL"
grep -q 'CC BY 4.0' "$UPSTREAM/landing.html.part" || { echo "FATAL: landing page no longer states CC BY 4.0" >&2; exit 1; }
grep -q 'hvvwn1kfwf7qt48z' "$UPSTREAM/landing.html.part" || { echo "FATAL: landing page is not the expected dataset" >&2; exit 1; }
mv "$UPSTREAM/landing.html.part" "$UPSTREAM/landing.html"
echo "landing page ok: states 'CC BY 4.0'"

# ---------------------------------------------- tar head (metadata + license)
HEAD_FILE="$UPSTREAM/tar_head_0_17919.bin"
if ! { [[ -f "$HEAD_FILE" ]] && echo "$TAR_HEAD_SHA256  $HEAD_FILE" | sha256sum -c --status -; }; then
  rm -f "$HEAD_FILE.part"
  range_get "$CONTENT_URL" 0 $((TAR_HEAD_BYTES - 1)) "$HEAD_FILE.part"
  echo "$TAR_HEAD_SHA256  $HEAD_FILE.part" | sha256sum -c --status - || { echo "FATAL: tar head sha256 mismatch" >&2; exit 1; }
  mv "$HEAD_FILE.part" "$HEAD_FILE"
fi
python3 -I -B - "$HEAD_FILE" "$ZIP_SIZE" <<'EOF'
import sys
d = open(sys.argv[1], "rb").read()
h = d[17408:17920]
name = h[:100].rstrip(b"\0").decode()
assert name == "10.35097-hvvwn1kfwf7qt48z/data/dataset/Data.zip", name
sz = h[124:136]
size = int.from_bytes(sz[1:], "big") if sz[0] & 0x80 else int(sz.rstrip(b"\0 "), 8)
assert size == int(sys.argv[2]), size
xml = d[4608:4608 + 10092].decode("utf-8")
assert "<controlledRights>CC BY 4.0 Attribution</controlledRights>" in xml
assert '<identifier identifierType="DOI">10.35097/hvvwn1kfwf7qt48z</identifier>' in xml
assert "DMC 60 H" in xml and "SINUMERIK" in xml
print("tar head ok: Data.zip size=%d, metadata rights 'CC BY 4.0 Attribution'" % size)
EOF

# --------------------------------------------------- zip central directory
CD_FILE="$UPSTREAM/data_zip_cd_tail.bin"
if ! { [[ -f "$CD_FILE" ]] && echo "$CD_TAIL_SHA256  $CD_FILE" | sha256sum -c --status -; }; then
  rm -f "$CD_FILE.part"
  range_get "$CONTENT_URL" $((ZIP_BASE + CD_OFFSET)) $((ZIP_BASE + ZIP_SIZE - 1)) "$CD_FILE.part"
  echo "$CD_TAIL_SHA256  $CD_FILE.part" | sha256sum -c --status - || { echo "FATAL: central directory sha256 mismatch" >&2; exit 1; }
  mv "$CD_FILE.part" "$CD_FILE"
fi
python3 -I -B "$RECIPE_DIR/scripts/zipcd.py" check "$CD_FILE" "$MEMBERS_TSV"

# ------------------------------------------------------------- members
count=0; reused=0; fetched=0; total_bytes=0
while IFS=$'\t' read -r -u 3 exp _name _m _fl _crc csize _usize _lho status _reason; do
  [[ "$status" == "keep" ]] || { echo "skip excluded member $exp"; continue; }
  [[ "$exp" =~ ^[A-Z0-9-]+$ ]] || { echo "FATAL: unexpected experiment id $exp" >&2; exit 1; }
  count=$((count + 1))
  out="$MEMBERS/$exp.member"; side="$MEMBERS/$exp.json"; raw="$MEMBERS/$exp.range.part"
  if [[ -f "$out" && -f "$side" ]] && python3 -I -B "$RECIPE_DIR/scripts/member.py" reuse "$out" "$side" "$MEMBERS_TSV" "$exp"; then
    reused=$((reused + 1)); total_bytes=$((total_bytes + $(stat -c %s "$out")))
    continue
  fi
  rm -f "$out" "$side"
  read -r start end < <(python3 -I -B "$RECIPE_DIR/scripts/member.py" range "$MEMBERS_TSV" "$exp" "$SLACK")
  (( end <= ZIP_BASE + ZIP_SIZE - 1 )) || end=$((ZIP_BASE + ZIP_SIZE - 1))
  range_get "$CONTENT_URL" "$start" "$end" "$raw"
  if ! python3 -I -B "$RECIPE_DIR/scripts/member.py" trim "$raw" "$MEMBERS_TSV" "$exp" "$out.part" > "$side.part"; then
    echo "FATAL: member $exp failed validation (removing the fetched range)" >&2
    rm -f "$out.part" "$side.part" "$raw"; exit 1
  fi
  rm -f "$raw"
  mv "$out.part" "$out"; mv "$side.part" "$side"
  fetched=$((fetched + 1)); total_bytes=$((total_bytes + $(stat -c %s "$out")))
  echo "[$(date -Is)] $count/$EXPECTED_KEEP $exp member_bytes=$(stat -c %s "$out") compressed=$csize"
done 3< <(tail -n +2 "$MEMBERS_TSV")

[[ "$count" == "$EXPECTED_KEEP" ]] || { echo "FATAL: kept member count $count != $EXPECTED_KEEP" >&2; exit 1; }
n_ok=$(find "$MEMBERS" -maxdepth 1 -name '*.member' | wc -l)
[[ "$n_ok" == "$EXPECTED_KEEP" ]] || { echo "FATAL: $n_ok members on disk, expected $EXPECTED_KEEP" >&2; exit 1; }
echo "[$(date -Is)] download done members=$count fetched=$fetched reused=$reused member_bytes=$total_bytes"
