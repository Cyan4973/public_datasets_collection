#!/usr/bin/env bash
# Fetch, for each of the 30 AbacusSummit small boxes pinned in sources.tsv,
# three byte ranges of halos/z0.500/halo_info/halo_info_000.asdf:
#   1. the ASDF YAML tree [0, tree_bytes) plus the 4-byte magic of block 0
#   2. the '#ASDF BLOCK INDEX' tail [index_offset, file end)
#   3. the complete ASDF block holding data.N (54-byte block header + payload)
# Each range must match its pinned size and SHA-256 (tree, index) or decode
# to uint32[n_halos] whose MD5 equals the ASDF block checksum (N block).
# Nothing else of the ~1.2 GB files is downloaded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="desi_abacussummit_small_compaso_halo_npart_u32"
PINS="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/abacus_asdf.py"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-abacussummit/1.0"
LICENSE_URL="https://data.desi.lbl.gov/doc/acknowledgments/"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$HELPER" selftest

# License evidence: the DESI data portal license page must still grant CC BY 4.0.
license_page="$DOWNLOAD_DIR/acknowledgments.html"
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 2000000 \
  --user-agent "$UA" -o "$license_page.part" "$LICENSE_URL"
mv "$license_page.part" "$license_page"
if ! sed 's/<[^>]*>//g' "$license_page" | tr -s ' \n' ' ' | grep -q 'licensed under the Creative Commons Attribution 4.0 International License'; then
  echo "FATAL: DESI license page no longer states CC BY 4.0" >&2
  exit 1
fi
echo "license_ok url=$LICENSE_URL"

# fetch_range URL START END OUT: exact byte range with manual resume. Each
# attempt requests only the missing tail, insists on HTTP 206 and caps the
# response size so a server that ignores Range cannot pull a whole file.
# Transfers are bounded by stall detection (--speed-limit/--speed-time), not
# by wall time.
fetch_range() {
  local url="$1" start="$2" end="$3" out="$4"
  local expected=$((end - start + 1))
  local part="$out.part" chunk="$out.chunk"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$expected" ]; then
    return 0
  fi
  rm -f "$out"
  local attempt have code
  for attempt in $(seq 1 12); do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$expected" ]; then rm -f "$part"; have=0; fi
    [ "$have" = "$expected" ] && break
    rm -f "$chunk"
    code="$(curl -sS -L --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((expected - have + 1)) --user-agent "$UA" \
      -r "$((start + have))-$end" -o "$chunk" -w '%{http_code}' "$url" || true)"
    if [ "$code" = "200" ]; then
      rm -f "$chunk" "$part"
      echo "FATAL: server ignored the Range header for $url" >&2
      exit 1
    fi
    if [ "$code" = "206" ] && [ -f "$chunk" ]; then
      cat "$chunk" >> "$part"
    else
      echo "warn: attempt=$attempt http=$code url=$url range=$((start + have))-$end" >&2
    fi
    rm -f "$chunk"
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    [ "$have" = "$expected" ] && break
    sleep $((attempt < 6 ? attempt * 5 : 30))
  done
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" != "$expected" ]; then
    echo "FATAL: incomplete range $url $start-$end" >&2
    exit 1
  fi
  mv "$part" "$out"
}

sha_of() { sha256sum "$1" | cut -d' ' -f1; }

# Liveness: one-byte range GET against the first pinned file.
first_url="$(awk -F'\t' 'NR==2{print $2}' "$PINS")"
probe_code="$(curl -sS -L --max-time 60 -r 0-0 -o /dev/null -w '%{http_code}' --user-agent "$UA" "$first_url" || true)"
if [ "$probe_code" != "206" ]; then
  echo "FATAL: liveness range probe returned http=$probe_code for $first_url" >&2
  exit 1
fi

boxes=0
total_bytes=0
while IFS=$'\t' read -r -u 3 box url file_bytes last_modified crc32 tree_bytes tree_sha index_offset index_bytes index_sha n_source n_halos block_offset block_bytes used_size data_size block_md5 min_np pmass; do
  [ "$box" = "box" ] && continue
  # Same upstream object as pinned: size and Last-Modified must match.
  head="$(curl -fsSIL --retry 5 --retry-delay 3 --max-time 60 --user-agent "$UA" "$url" | tr -d '\r')"
  live_bytes="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  live_modified="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  if [ "$live_bytes" != "$file_bytes" ] || [ "$live_modified" != "$last_modified" ]; then
    echo "FATAL: $url changed: bytes=$live_bytes (pinned $file_bytes) last-modified=$live_modified (pinned $last_modified)" >&2
    exit 1
  fi

  tree="$DOWNLOAD_DIR/$box.tree.bin"
  fetch_range "$url" 0 $((tree_bytes + 3)) "$tree"
  if [ "$(head -c "$tree_bytes" "$tree" | sha256sum | cut -d' ' -f1)" != "$tree_sha" ]; then
    rm -f "$tree"; echo "FATAL: $box tree SHA-256 mismatch" >&2; exit 1
  fi
  info="$(python3 -I "$HELPER" header "$tree")"
  printf '%s' "$info" | python3 -I -c '
import json, sys
d = json.load(sys.stdin); n = d["N"]; h = d["header"]
box, src, nh = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
ok = (n == {"source": src, "datatype": "uint32", "byteorder": "little", "shape": [nh]}
      and h["SimName"] == box and h["Redshift"] == "0.5" and h["MinL1HaloNP"] == "35"
      and h["ParticleMassHMsun"] == sys.argv[4] and h["BoxSizeHMpc"] == "500.0" and h["ppd"] == "1728.0")
if not ok:
    sys.exit("FATAL: %s tree facts differ from pins: %s" % (box, json.dumps(d)))
' "$box" "$n_source" "$n_halos" "$pmass"

  idx="$DOWNLOAD_DIR/$box.index.bin"
  fetch_range "$url" "$index_offset" $((file_bytes - 1)) "$idx"
  if [ "$(sha_of "$idx")" != "$index_sha" ]; then
    rm -f "$idx"; echo "FATAL: $box block index SHA-256 mismatch" >&2; exit 1
  fi
  python3 -I "$HELPER" index "$idx" | python3 -I -c '
import json, sys
o = json.load(sys.stdin); s, off, nb = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
if o[s] != off or o[s + 1] - o[s] != nb:
    sys.exit("FATAL: block index disagrees with pinned N block offset/size")
' "$n_source" "$block_offset" "$block_bytes"

  blk="$DOWNLOAD_DIR/$box.N.block"
  echo "fetch box=$box n_halos=$n_halos range=$block_offset+$block_bytes"
  fetch_range "$url" "$block_offset" $((block_offset + block_bytes - 1)) "$blk"
  if ! res="$(python3 -I "$HELPER" validate-block --path "$blk" --n "$n_halos" --md5 "$block_md5")"; then
    rm -f "$blk"; echo "FATAL: $box N block failed validation" >&2; exit 1
  fi
  echo "valid box=$box $res"
  boxes=$((boxes + 1))
  total_bytes=$((total_bytes + tree_bytes + 4 + index_bytes + block_bytes))
done 3< "$PINS"

expected=$(($(wc -l < "$PINS") - 1))
if [ "$boxes" != "$expected" ]; then
  echo "FATAL: validated $boxes boxes, expected $expected" >&2
  exit 1
fi
echo "download_ok boxes=$boxes range_bytes=$total_bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
