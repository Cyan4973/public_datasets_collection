#!/usr/bin/env bash
# Download the 50 selected per-layer build command members (XYPT_L####.csv,
# raw deflate) of NIST mds2-2309 "Process Monitoring Dataset from the AMMT:
# Overhang Part X16" by HTTP byte range, never the ten 150-175 MB zips whole.
#
# Resources (public, anonymous; data.nist.gov redirects to the NIST OAR S3
# cache, which honours HTTP range requests):
#   * the RMM record JSON: license https://www.nist.gov/open/license,
#     accessLevel public, and the size + sha256 of the 10 XYPT zips, which
#     must equal the values pinned in members.tsv
#   * the 10 published XYPT_Lxxx-yyy.zip.sha256 files (64 hex chars each),
#     which must equal the same pinned sha256
#   * OverhangX16_In-situData_UserNotes.pdf (sha256-pinned documentation)
#   * the last 65,536 bytes of each XYPT zip (EOCD + central directory), which
#     must reproduce members.tsv exactly (offsets, sizes, CRC-32 of all 250
#     members)
#   * for the 50 selected layers (scripts/xypt_member.py select: CRC-32 dedupe,
#     then 50 evenly spaced of the 245 unique layers), the zip bytes from the
#     member's local header to the end of its compressed data.  Each member is
#     trimmed to header + data, fully inflated, and its size and CRC-32 checked
#     against the central directory before it is kept; the first and last
#     1,000 text lines must match the 'X, Y, P, T' 6-decimal format.
# Re-runs reuse validated members.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_ammt_overhang_x16_xypt_galvo_command_xy_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
UPSTREAM="$DOWNLOAD_DIR/upstream"
TAILS="$DOWNLOAD_DIR/zip_tails"
MEMBERS="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MEMBERS_TSV="$RECIPE_DIR/members.tsv"
RMM_URL="https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-2309"
BASE_URL="https://data.nist.gov/od/ds/ark:/88434/mds2-2309"
NOTES_SHA256="69392f928eb487cfde3671eb52ae425f1162970cd2ccd93a3a4c7774abe20319"
TAIL_BYTES=65536
LOCAL_SLACK=1024   # local header name + extra field allowance past the 30-byte header
EXPECTED_SELECTED=50
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$UPSTREAM" "$TAILS" "$MEMBERS" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# range_get URL START END OUT: fetch bytes [START, END], insist on exact length.
range_get() {
  local url="$1" start="$2" end="$3" out="$4" attempt
  local want=$((end - start + 1))
  for attempt in 1 2 3 4 5; do
    rm -f "$out"
    if "${CURL[@]}" --range "$start-$end" --max-filesize $((want + 1048576)) --output "$out" "$url"; then
      if [[ "$(stat -c %s "$out")" == "$want" ]]; then
        return 0
      fi
      echo "range length mismatch attempt=$attempt range=$start-$end got=$(stat -c %s "$out") want=$want" >&2
    else
      echo "range curl failed attempt=$attempt url=$url range=$start-$end" >&2
    fi
    sleep $((attempt * 5))
  done
  echo "FATAL: could not fetch range $start-$end of $url" >&2
  return 1
}

[[ "$(head -n 1 "$MEMBERS_TSV")" == $'layer\tmember_name\tzip_name\tzip_size\tzip_sha256\tlocal_header_offset\tcompressed_size\tuncompressed_size\tcrc32\tmethod' ]] \
  || { echo "FATAL: members.tsv header changed" >&2; exit 1; }

# ------------------------------------------------------------ record + notes
"${CURL[@]}" --max-time 300 --max-filesize 5000000 --output "$UPSTREAM/rmm_record.json.part" "$RMM_URL"
python3 -I - "$UPSTREAM/rmm_record.json.part" "$MEMBERS_TSV" <<'EOF'
import json, sys
rec = json.load(open(sys.argv[1]))["ResultData"][0]
assert rec["@id"] == "ark:/88434/mds2-2309", rec["@id"]
assert rec["license"] == "https://www.nist.gov/open/license", "license changed: %r" % rec["license"]
assert rec["accessLevel"] == "public", rec["accessLevel"]
assert "Overhang Part X16" in rec["title"], rec["title"]
comps = {c.get("filepath"): c for c in rec["components"] if c.get("filepath")}
pinned = {}
with open(sys.argv[2]) as f:
    head = f.readline().rstrip("\n").split("\t")
    for line in f:
        r = dict(zip(head, line.rstrip("\n").split("\t")))
        pinned[r["zip_name"]] = (int(r["zip_size"]), r["zip_sha256"])
assert len(pinned) == 10, len(pinned)
for name, (size, sha) in sorted(pinned.items()):
    c = comps.get(name)
    assert c is not None, "record no longer lists %s" % name
    assert c["size"] == size, "%s size %s != pinned %s" % (name, c["size"], size)
    assert c["checksum"]["hash"] == sha, "%s sha256 changed" % name
print("record ok: license=%s accessLevel=public version=%s; 10 XYPT zips match pinned size+sha256"
      % (rec["license"], rec.get("version")))
EOF
mv "$UPSTREAM/rmm_record.json.part" "$UPSTREAM/rmm_record.json"

NOTES="$UPSTREAM/OverhangX16_In-situData_UserNotes.pdf"
if ! { [[ -f "$NOTES" ]] && echo "$NOTES_SHA256  $NOTES" | sha256sum -c --status -; }; then
  "${CURL[@]}" --max-time 300 --max-filesize 2000000 --output "$NOTES.part" "$BASE_URL/OverhangX16_In-situData_UserNotes.pdf"
  echo "$NOTES_SHA256  $NOTES.part" | sha256sum -c --status - || { echo "FATAL: user notes sha256 mismatch" >&2; exit 1; }
  mv "$NOTES.part" "$NOTES"
fi
echo "user notes ok: sha256=$NOTES_SHA256"

# ------------------------------------- published sha256 sidecars + zip tails
while IFS=$'\t' read -r zname zsize zsha; do
  side="$UPSTREAM/$zname.sha256"
  "${CURL[@]}" --max-time 120 --max-filesize 4096 --output "$side.part" "$BASE_URL/$zname.sha256"
  got="$(tr -d ' \t\r\n' < "$side.part" | cut -c1-64)"
  [[ "$got" == "$zsha" && "$(tr -d ' \t\r\n' < "$side.part" | wc -c)" -ge 64 ]] \
    || { echo "FATAL: published $zname.sha256 ($got) != pinned $zsha" >&2; exit 1; }
  mv "$side.part" "$side"
  tail_file="$TAILS/$zname.tail"
  if [[ ! -f "$tail_file" ]] || ! python3 -I "$RECIPE_DIR/scripts/zipdir.py" check "$MEMBERS_TSV" "$zname" "$zsize" "$tail_file" >/dev/null 2>&1; then
    range_get "$BASE_URL/$zname" "$((zsize - TAIL_BYTES))" "$((zsize - 1))" "$tail_file.part"
    mv "$tail_file.part" "$tail_file"
  fi
  python3 -I "$RECIPE_DIR/scripts/zipdir.py" check "$MEMBERS_TSV" "$zname" "$zsize" "$tail_file"
done < <(awk -F'\t' 'NR > 1 { print $3 "\t" $4 "\t" $5 }' "$MEMBERS_TSV" | sort -u)

# ------------------------------------------------------------ selected members
SELECTED="$DOWNLOAD_DIR/selected_members.tsv"
python3 -I "$RECIPE_DIR/scripts/xypt_member.py" select "$MEMBERS_TSV" > "$SELECTED"
[[ "$(wc -l < "$SELECTED")" == "$EXPECTED_SELECTED" ]] || { echo "FATAL: selection size changed" >&2; exit 1; }

count=0; reused=0; fetched=0; total_bytes=0
while IFS=$'\t' read -r -u 3 layer member zname zsize _zsha lo csize _usize _crc _method; do
  [[ "$layer" =~ ^[0-9]+$ && "$member" == "XYPT_L$(printf '%04d' "$layer").csv" ]] \
    || { echo "FATAL: malformed selection row for layer $layer" >&2; exit 1; }
  count=$((count + 1))
  stem="$MEMBERS/XYPT_L$(printf '%04d' "$layer")"
  out="$stem.member"; side="$stem.json"; raw="$stem.range.part"
  if [[ -f "$out" && -f "$side" ]] && python3 -I "$RECIPE_DIR/scripts/xypt_member.py" reuse "$out" "$MEMBERS_TSV" "$layer"; then
    reused=$((reused + 1))
    total_bytes=$((total_bytes + $(stat -c %s "$out")))
    continue
  fi
  rm -f "$out" "$side"
  end=$((lo + 30 + LOCAL_SLACK + csize - 1))
  (( end > zsize - 1 )) && end=$((zsize - 1))
  range_get "$BASE_URL/$zname" "$lo" "$end" "$raw"
  python3 -I "$RECIPE_DIR/scripts/xypt_member.py" trim "$raw" "$MEMBERS_TSV" "$layer" "$out.part" > "$side.part" \
    || { echo "FATAL: layer $layer member failed validation" >&2; rm -f "$out.part" "$side.part"; exit 1; }
  rm -f "$raw"
  mv "$out.part" "$out"
  mv "$side.part" "$side"
  fetched=$((fetched + 1))
  total_bytes=$((total_bytes + $(stat -c %s "$out")))
  echo "[$(date -Is)] $count/$EXPECTED_SELECTED layer=$layer zip=$zname member_bytes=$(stat -c %s "$out")"
done 3< "$SELECTED"

[[ "$count" == "$EXPECTED_SELECTED" ]] || { echo "FATAL: member count $count != $EXPECTED_SELECTED" >&2; exit 1; }
n_ok=$(find "$MEMBERS" -maxdepth 1 -name 'XYPT_L*.member' | wc -l)
[[ "$n_ok" == "$EXPECTED_SELECTED" ]] || { echo "FATAL: $n_ok members on disk, expected $EXPECTED_SELECTED" >&2; exit 1; }
echo "[$(date -Is)] download done members=$count fetched=$fetched reused=$reused member_bytes=$total_bytes"
