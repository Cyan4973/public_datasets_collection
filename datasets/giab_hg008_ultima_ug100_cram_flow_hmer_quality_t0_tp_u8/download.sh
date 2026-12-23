#!/usr/bin/env bash
# Fetch 60 pinned CRAM 3.0 data containers (30 per CRAM, evenly spaced over
# chr1-22,X by .crai row) of the two GRCh38-GIABv3 Ultima UG100 CRAMs of NIST
# GIAB HG008 (normal duodenal tissue 234x, tumour cell line 306x), plus each
# CRAM's file definition + SAM header container, both .crai indexes, the release
# README (NIST data use policy) and checksum.md5. The GRCh37 and CHM13 copies
# (same reads) are never touched. Containers are byte ranges of 250+ GB objects;
# integrity is checked per container (container-header CRC32 + every block
# CRC32), because the whole-file md5 cannot be checked on a range.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg008_ultima_ug100_cram_flow_hmer_quality_t0_tp_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR/containers" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE_URL="https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data_somatic/HG008/Liss_lab/Ultima_UG100-WGS_20240530"
CRAMS="$RECIPE_DIR/scripts/crams.tsv"
CONTAINERS="$RECIPE_DIR/scripts/containers.tsv"
EXPECTED_CONTAINERS=60

small_get() {
  # small_get URL TARGET MAXBYTES
  curl -fsSL --retry 5 --retry-delay 5 --max-time 600 --max-filesize "$3" -o "$2.part" "$1"
  mv "$2.part" "$2"
}

fetch_range() {
  # fetch_range URL START LENGTH TARGET: resumable offset-range transfer of
  # bytes START..START+LENGTH-1; only 206 responses whose Content-Range starts
  # at the current offset are appended.
  local url="$1" start="$2" length="$3" target="$4" part="$4.part" attempt=0 have want rc got chunk headers
  touch "$part"
  while :; do
    have="$(wc -c < "$part" | tr -d ' ')"
    if (( have == length )); then break; fi
    if (( have > length )); then echo "partial file larger than range: $have > $length" >&2; rm -f "$part"; return 1; fi
    attempt=$((attempt + 1))
    if (( attempt > 30 )); then echo "giving up after $((attempt - 1)) attempts at $have bytes" >&2; return 1; fi
    want=$((length - have))
    chunk="$part.chunk"
    headers="$part.headers"
    rm -f "$chunk" "$headers"
    set +e
    curl -fsSL --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --max-filesize "$want" -r "$((start + have))-$((start + length - 1))" \
      -D "$headers" -o "$chunk" "$url"
    rc=$?
    set -e
    got=0
    [[ -f "$chunk" ]] && got="$(wc -c < "$chunk" | tr -d ' ')"
    if grep -qiE "^content-range: bytes $((start + have))-" "$headers" 2>/dev/null && (( got <= want )); then
      if (( got > 0 )); then cat "$chunk" >> "$part"; fi
    else
      echo "response is not a 206 at offset $((start + have)) (rc=$rc); discarding $got bytes" >&2
    fi
    rm -f "$chunk" "$headers"
    if (( rc != 0 )); then sleep 5; fi
  done
  mv "$part" "$target"
}

# 1. License evidence and whole-object checksums.
small_get "$BASE_URL/README_Ultima.md" "$DOWNLOAD_DIR/README_Ultima.md" 200000
small_get "$BASE_URL/checksum.md5" "$DOWNLOAD_DIR/checksum.md5" 100000
README="$DOWNLOAD_DIR/README_Ultima.md"
grep -q "NIST Data Use Policy" "$README" || { echo "README lacks the NIST Data Use Policy section" >&2; exit 1; }
grep -q "title 17 United States Code Section 105" "$README" || { echo "README lacks the 17 USC 105 statement" >&2; exit 1; }
grep -q "You may improve, modify, and create derivative works of the data or any portion of the data, and you may copy and distribute such modifications or works" "$README" \
  || { echo "README no longer grants derivative works / redistribution" >&2; exit 1; }
grep -q "UG 100 Sequencer" "$README" || { echo "README does not describe a UG100 run" >&2; exit 1; }
echo "license_check=ok NIST data use policy (17 USC 105; derivative works and redistribution permitted)"

# 2. Per CRAM: pinned md5s listed, HEAD size/Last-Modified unchanged, .crai
#    fetched and md5-checked, file definition + SAM header container fetched.
while IFS=$'\t' read -r code fname size lastmod md5 crai_size crai_md5 header_bytes sample_tag rg <&3; do
  [[ "$code" == "cram" ]] && continue
  url="$BASE_URL/$fname"
  grep -qE "^$md5  $fname\$" "$DOWNLOAD_DIR/checksum.md5" || { echo "checksum.md5 no longer lists $md5 for $fname" >&2; exit 1; }
  grep -qE "^$crai_md5  $fname.crai\$" "$DOWNLOAD_DIR/checksum.md5" || { echo "checksum.md5 no longer lists $crai_md5 for $fname.crai" >&2; exit 1; }
  head_out="$(curl -sSIL --retry 5 --retry-delay 5 --max-time 120 "$url" | tr -d '\r')"
  got_size="$(printf '%s\n' "$head_out" | grep -i '^content-length:' | tail -1 | awk '{print $2}')"
  got_lm="$(printf '%s\n' "$head_out" | grep -i '^last-modified:' | tail -1 | sed -e 's/^[^:]*: *//')"
  if [[ "$got_size" != "$size" || "$got_lm" != "$lastmod" ]]; then
    echo "object changed upstream: $fname size=$got_size (pinned $size) last-modified='$got_lm' (pinned '$lastmod')" >&2
    exit 1
  fi
  crai="$DOWNLOAD_DIR/$fname.crai"
  if [[ ! -f "$crai" ]] || [[ "$(md5sum "$crai" | awk '{print $1}')" != "$crai_md5" ]]; then
    small_get "$url.crai" "$crai" $((crai_size + 1))
  fi
  [[ "$(md5sum "$crai" | awk '{print $1}')" == "$crai_md5" ]] || { echo "$fname.crai md5 mismatch" >&2; exit 1; }
  hdr="$DOWNLOAD_DIR/${code}_header.cram"
  if [[ ! -f "$hdr" || "$(wc -c < "$hdr" | tr -d ' ')" != "$header_bytes" ]]; then
    code_http="$(curl -sSL -r 0-0 -o /dev/null -w '%{http_code}' --max-time 60 "$url" || true)"
    [[ "$code_http" == "206" ]] || { echo "liveness check failed for $fname: HTTP $code_http" >&2; exit 1; }
    fetch_range "$url" 0 "$header_bytes" "$hdr"
  fi
  echo "cram_ok $code $fname size=$size crai_md5=$crai_md5 header_bytes=$header_bytes"
done 3< "$CRAMS"
# The pins must be exactly the documented .crai selection.
python3 -I -B "$RECIPE_DIR/scripts/select_containers.py" "$DOWNLOAD_DIR" --check

# 3. Pinned containers (exact byte ranges).
n_listed="$(tail -n +2 "$CONTAINERS" | grep -c .)"
[[ "$n_listed" == "$EXPECTED_CONTAINERS" ]] || { echo "containers.tsv lists $n_listed, expected $EXPECTED_CONTAINERS" >&2; exit 1; }
declare -A CRAM_FILE
while IFS=$'\t' read -r code fname _rest <&3; do
  [[ "$code" == "cram" ]] && continue
  CRAM_FILE[$code]="$fname"
done 3< "$CRAMS"
while IFS=$'\t' read -r sid code ref_id chrom ref_start span off len n_rec n_bases crc sha <&3; do
  [[ "$sid" == "sample_id" ]] && continue
  target="$DOWNLOAD_DIR/containers/$sid.cram_container"
  if [[ -f "$target" && "$(wc -c < "$target" | tr -d ' ')" == "$len" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "cache_hit $sid"
    continue
  fi
  echo "[$(date -Is)] fetch $sid ${CRAM_FILE[$code]} bytes=$off+$len"
  fetch_range "$BASE_URL/${CRAM_FILE[$code]}" "$off" "$len" "$target"
done 3< "$CONTAINERS"

# 4. Semantic validation: CRAM 3.0 headers in the pinned regime, .crai rows
#    matching the pins, every container header CRC32 and block CRC32 valid,
#    only raw/gzip/rANS4x8 blocks; record sha256 per container.
DOWNLOAD_DIR="$DOWNLOAD_DIR" SCRIPTS="$RECIPE_DIR/scripts" python3 -I -B - <<'PY'
import csv, gzip, hashlib, os, sys
sys.path.insert(0, os.environ["SCRIPTS"])
import cram30 as c
import header_check as hc

ddir = os.environ["DOWNLOAD_DIR"]
scripts = os.environ["SCRIPTS"]
crams = list(csv.DictReader(open(os.path.join(scripts, "crams.tsv"), encoding="utf-8"), delimiter="\t"))
pins = list(csv.DictReader(open(os.path.join(scripts, "containers.tsv"), encoding="utf-8"), delimiter="\t"))
crai_rows = {}
for cr in crams:
    hc.check_header_file(os.path.join(ddir, f"{cr['cram']}_header.cram"), cr)
    rows = [tuple(map(int, l.split("\t"))) for l in gzip.open(os.path.join(ddir, cr["file_name"] + ".crai"), "rt") if l.strip()]
    if rows[0][3] != int(cr["header_bytes"]):
        raise SystemExit(f"{cr['cram']}: first .crai container offset {rows[0][3]} != pinned header_bytes")
    crai_rows[cr["cram"]] = {r[3]: r for r in rows}
    print(f"header_ok {cr['cram']} crai_rows={len(rows)}")
inv = ["sample_id\tbyte_length\tsha256\tn_blocks"]
for p in pins:
    row = crai_rows[p["cram"]].get(int(p["byte_offset"]))
    if row is None or (row[0], row[1], row[2]) != (int(p["ref_id"]), int(p["ref_start"]), int(p["span"])):
        raise SystemExit(f"{p['sample_id']}: .crai has no matching row at offset {p['byte_offset']}")
    path = os.path.join(ddir, "containers", p["sample_id"] + ".cram_container")
    buf = open(path, "rb").read()
    if len(buf) != int(p["byte_length"]):
        raise SystemExit(f"{p['sample_id']}: {len(buf)} bytes != {p['byte_length']}")
    try:
        h = c.parse_container_header(buf, 0)
        got = (h["ref_id"], h["start"], h["span"], h["n_records"], h["n_bases"], f"{h['crc32']:08x}")
        want = (int(p["ref_id"]), int(p["ref_start"]), int(p["span"]), int(p["n_records"]), int(p["n_bases"]), p["header_crc32"])
        if got != want:
            raise c.CramError(f"container header {got} != pinned {want}")
        if h["header_size"] + h["length"] != len(buf):
            raise c.CramError("container length does not fill the range")
        q = h["header_size"]
        for _ in range(h["n_blocks"]):
            q = c.parse_block(buf, q)["end"]
        if q != len(buf):
            raise c.CramError("blocks do not end at the container end")
    except c.CramError as exc:
        os.replace(path, path + ".bad")
        raise SystemExit(f"{p['sample_id']}: invalid container ({exc}); moved aside")
    sha = hashlib.sha256(buf).hexdigest()
    if p["sha256"] not in ("", "-") and sha != p["sha256"]:
        os.replace(path, path + ".bad")
        raise SystemExit(f"{p['sample_id']}: sha256 {sha} != pinned {p['sha256']}")
    inv.append(f"{p['sample_id']}\t{len(buf)}\t{sha}\t{h['n_blocks']}")
open(os.path.join(ddir, "container_inventory.tsv"), "w", encoding="utf-8").write("\n".join(inv) + "\n")
print(f"semantic_validation=ok containers={len(pins)} (container + block CRC32 verified)")
PY

total="$(du -cb "$DOWNLOAD_DIR" | tail -1 | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_total=$total"
