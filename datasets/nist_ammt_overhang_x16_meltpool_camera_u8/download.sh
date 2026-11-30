#!/usr/bin/env bash
# Download bounded byte-range prefixes of the 250 per-layer coaxial melt-pool
# camera TIFF stacks (MPMcamera_L0001.tif .. MPMcamera_L0250.tif) of NIST
# mds2-2309 "Process Monitoring Dataset from the AMMT: Overhang Part X16",
# never the 3-6 GB zips themselves.
#
# Resources (all public, anonymous; data.nist.gov redirects to the NIST OAR
# S3 cache, which honours HTTP range requests):
#   * the RMM record JSON (license https://www.nist.gov/open/license,
#     accessLevel public, pinned size + sha256 of the 10 MPMcameraTIF zips)
#   * OverhangX16_In-situData_UserNotes.pdf (sha256-pinned documentation)
#   * for each of the 10 MPMcameraTIF_Lxxx-yyy.zip archives, the last 131,072
#     bytes (EOCD [+ zip64 locator/record] + central directory), which must
#     reproduce the pinned rows of sources.tsv exactly
#   * for each of the 250 members, zip bytes from its local header onward:
#     2.25 MiB first, then 0.5 MiB more at a time until the Deflate64 stream
#     decodes past the first 1,000 frames of the stack (+128 KiB margin).
#     scripts/member.py checks the local header against sources.tsv, decodes
#     with the pure-stdlib Deflate64 decoder, parses the big-endian ImageJ TIFF
#     header (120x120, 8-bit, 1 sample, uncompressed) and ties the header's
#     frame count to the central-directory size; a JSON sidecar records the
#     prefix size/sha256.  Re-runs reuse validated prefixes and resume partial
#     ones.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_ammt_overhang_x16_meltpool_camera_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
UPSTREAM="$DOWNLOAD_DIR/upstream"
TAILS="$DOWNLOAD_DIR/zip_tails"
MEMBERS="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
RMM_URL="https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-2309"
BASE_URL="https://data.nist.gov/od/ds/ark:/88434/mds2-2309"
NOTES_SHA256="69392f928eb487cfde3671eb52ae425f1162970cd2ccd93a3a4c7774abe20319"
TAIL_BYTES=131072
INITIAL_BYTES=2359296   # 2.25 MiB
STEP_BYTES=524288       # 0.5 MiB
MAX_PREFIX=16777216     # 16 MiB hard ceiling per member
NEED_FRAMES=1000
MARGIN=131072
EXPECTED_LAYERS=250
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

# ------------------------------------------------------------ record + notes
"${CURL[@]}" --max-time 300 --max-filesize 5000000 --output "$UPSTREAM/rmm_record.json.part" "$RMM_URL"
python3 -I - "$UPSTREAM/rmm_record.json.part" "$SOURCES" <<'EOF'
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
print("record ok: license=%s accessLevel=public version=%s; 10 MPMcameraTIF zips match pinned size+sha256"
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

# ------------------------------------------------------- central directories
[[ "$(head -n 1 "$SOURCES")" == $'layer\tmember_name\tzip_name\tzip_size\tzip_sha256\tlocal_header_offset\tcompressed_size\tuncompressed_size\tcrc32\tmethod' ]] \
  || { echo "FATAL: sources.tsv header changed" >&2; exit 1; }
while IFS=$'\t' read -r zname zsize; do
  tail_file="$TAILS/$zname.tail"
  if [[ ! -f "$tail_file" ]] || ! python3 -I "$RECIPE_DIR/scripts/zipdir.py" check "$SOURCES" "$zname" "$zsize" "$tail_file" >/dev/null 2>&1; then
    range_get "$BASE_URL/$zname" "$((zsize - TAIL_BYTES))" "$((zsize - 1))" "$tail_file.part"
    mv "$tail_file.part" "$tail_file"
  fi
  python3 -I "$RECIPE_DIR/scripts/zipdir.py" check "$SOURCES" "$zname" "$zsize" "$tail_file"
done < <(awk -F'\t' 'NR > 1 { print $3 "\t" $4 }' "$SOURCES" | sort -u)

# ------------------------------------------------------------ member prefixes
count=0; reused=0; fetched=0; total_bytes=0
while IFS=$'\t' read -r -u 3 layer member zname zsize _zsha lo csize _usize _crc _method; do
  [[ "$layer" == "layer" ]] && continue
  [[ "$layer" =~ ^[0-9]+$ && "$member" == "MPMcamera_L$(printf '%04d' "$layer").tif" ]] \
    || { echo "FATAL: malformed sources.tsv row for layer $layer" >&2; exit 1; }
  count=$((count + 1))
  stem="$MEMBERS/MPMcamera_L$(printf '%04d' "$layer")"
  prefix="$stem.prefix"; side="$stem.json"; part="$stem.prefix.part"
  if [[ -f "$prefix" && -f "$side" ]] && python3 -I "$RECIPE_DIR/scripts/member.py" reuse "$prefix" "$side" "$SOURCES" "$layer"; then
    reused=$((reused + 1))
    total_bytes=$((total_bytes + $(stat -c %s "$prefix")))
    continue
  fi
  rm -f "$prefix" "$side"
  member_end=$((lo + 30 + 64 + 64 + csize))   # generous bound: name + zip64 extra
  have=0
  [[ -f "$part" ]] && have=$(stat -c %s "$part")
  target=$INITIAL_BYTES
  while :; do
    (( target > MAX_PREFIX )) && { echo "FATAL: layer $layer needs more than $MAX_PREFIX prefix bytes" >&2; exit 1; }
    if (( have < target )); then
      end=$((lo + target - 1))
      (( end > member_end - 1 )) && end=$((member_end - 1))
      if (( lo + have <= end )); then
        range_get "$BASE_URL/$zname" "$((lo + have))" "$end" "$part.chunk"
        cat "$part.chunk" >> "$part"
        rm -f "$part.chunk"
        have=$(stat -c %s "$part")
      fi
    fi
    set +e
    summary="$(python3 -I "$RECIPE_DIR/scripts/member.py" check "$part" "$SOURCES" "$layer" "$NEED_FRAMES" "$MARGIN")"
    rc=$?
    set -e
    if (( rc == 0 )); then
      break
    elif (( rc == 3 )); then
      target=$(( (have > target ? have : target) + STEP_BYTES ))
    else
      echo "FATAL: layer $layer prefix failed validation (rc=$rc)" >&2
      exit 1
    fi
  done
  printf '%s\n' "$summary" > "$side.part"
  mv "$part" "$prefix"
  mv "$side.part" "$side"
  fetched=$((fetched + 1))
  total_bytes=$((total_bytes + have))
  echo "[$(date -Is)] $count/$EXPECTED_LAYERS layer=$layer zip=$zname prefix_bytes=$have"
done 3< "$SOURCES"

[[ "$count" == "$EXPECTED_LAYERS" ]] || { echo "FATAL: layer count $count != $EXPECTED_LAYERS" >&2; exit 1; }
n_ok=$(find "$MEMBERS" -maxdepth 1 -name 'MPMcamera_L*.prefix' | wc -l)
[[ "$n_ok" == "$EXPECTED_LAYERS" ]] || { echo "FATAL: $n_ok prefixes on disk, expected $EXPECTED_LAYERS" >&2; exit 1; }
echo "[$(date -Is)] download done layers=$count fetched=$fetched reused=$reused member_prefix_bytes=$total_bytes"
