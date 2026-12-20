#!/usr/bin/env bash
# Fetch a fixed 96 MiB byte-range prefix of each of the 3 UCSC ultra-long
# PromethION flowcell FASTQs of GIAB HG002 (GM24385_1/2/3.fastq.gz, NIST GIAB
# FTP, CC0), plus the dataset README (license evidence) and metadata csv
# (flowcell / kit / basecaller contract). Each full object is pinned by size
# and Last-Modified (HEAD), the first 16 MiB of each object by SHA-256
# (sources.tsv); each full prefix SHA-256 is recorded in prefix_inventory.tsv
# and re-checked by build.sh and verify.sh.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg002_ucsc_promethion_ont_read_phred_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE_URL="https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/UCSC_Ultralong_OxfordNanopore_Promethion"
SOURCES="$RECIPE_DIR/sources.tsv"
# Fixed prefix per FASTQ: bytes 0..100663295 (96 MiB). 3 x 96 MiB = 301,989,888 bytes.
PREFIX_BYTES=100663296
HEAD_BYTES=16777216
EXPECTED_FILES=3
METADATA_SHA256="b6f17642269f6ff7fbc19702cd2e5659fef3a6f3dfe8b7cf82cbc9a579d59f91"

small_get() {
  # small_get URL TARGET MAXBYTES
  curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --max-filesize "$3" -o "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. License evidence and run metadata.
README_MD="$DOWNLOAD_DIR/README_ONT-UL_UCSC_HG002.md"
small_get "$BASE_URL/README_ONT-UL_UCSC_HG002.md" "$README_MD" 200000
grep -q '^Licenses/restrictions placed on the data, or limitations of reuse: CC0' "$README_MD" \
  || { echo "README no longer states the CC0 license line" >&2; exit 1; }
grep -q '17 United States Code Section 105' "$README_MD" \
  || { echo "README no longer carries the NIST 17 USC 105 data use policy" >&2; exit 1; }
grep -q 'dna_r9.4.1_450bps_flipflop' "$README_MD" \
  || { echo "README no longer names the flip-flop basecall config" >&2; exit 1; }
echo "license_check=ok CC0 + NIST 17 USC 105 sha256=$(sha256sum "$README_MD" | awk '{print $1}')"

METADATA_CSV="$DOWNLOAD_DIR/HG002_ONT-UL_UCSC_20200508_metadata.csv"
small_get "$BASE_URL/HG002_ONT-UL_UCSC_20200508_metadata.csv" "$METADATA_CSV" 100000
got_meta_sha="$(sha256sum "$METADATA_CSV" | awk '{print $1}')"
[[ "$got_meta_sha" == "$METADATA_SHA256" ]] \
  || { echo "metadata csv changed upstream: sha256=$got_meta_sha (pinned $METADATA_SHA256)" >&2; exit 1; }
echo "metadata_check=ok sha256=$got_meta_sha"

n_listed="$(tail -n +2 "$SOURCES" | grep -c .)"
[[ "$n_listed" == "$EXPECTED_FILES" ]] || { echo "sources.tsv lists $n_listed files, expected $EXPECTED_FILES" >&2; exit 1; }

fetch_prefix() {
  # fetch_prefix URL TARGET: resumable offset-range transfer of PREFIX_BYTES.
  local url="$1" target="$2" part="$2.part" attempt=0 have want rc got chunk headers
  touch "$part"
  while :; do
    have="$(wc -c < "$part" | tr -d ' ')"
    if (( have == PREFIX_BYTES )); then break; fi
    if (( have > PREFIX_BYTES )); then echo "partial file larger than prefix: $have" >&2; return 1; fi
    attempt=$((attempt + 1))
    if (( attempt > 40 )); then echo "giving up after $((attempt - 1)) attempts at $have bytes" >&2; return 1; fi
    want=$((PREFIX_BYTES - have))
    chunk="$part.chunk"
    headers="$part.headers"
    rm -f "$chunk" "$headers"
    set +e
    curl -fsSL --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --max-filesize "$want" -r "$have-$((PREFIX_BYTES - 1))" \
      -D "$headers" -o "$chunk" "$url"
    rc=$?
    set -e
    got=0
    [[ -f "$chunk" ]] && got="$(wc -c < "$chunk" | tr -d ' ')"
    # Only append bytes from a 206 whose Content-Range starts at our offset.
    if tr -d '\r' < "$headers" 2>/dev/null | grep -qiE "^content-range: bytes $have-" && (( got <= want )); then
      if (( got > 0 )); then cat "$chunk" >> "$part"; fi
    else
      echo "response is not a 206 at offset $have (rc=$rc); discarding $got bytes" >&2
    fi
    rm -f "$chunk" "$headers"
    if (( rc != 0 )); then sleep 5; fi
  done
  mv "$part" "$target"
}

# 2. Per FASTQ: pin the full object (HEAD: size + Last-Modified), fetch its prefix.
INVENTORY_TSV="$DOWNLOAD_DIR/prefix_inventory.tsv"
printf 'ordinal\tsample_label\tflowcell_id\tfile\tfull_size_bytes\tprefix_file\tprefix_bytes\tprefix_sha256\n' > "$INVENTORY_TSV.part"
while IFS=$'\t' read -r ordinal label flowcell file size lastmod head_sha <&3; do
  [[ "$ordinal" == "ordinal" ]] && continue
  url="$BASE_URL/$file"
  target="$DOWNLOAD_DIR/${label}.prefix_${PREFIX_BYTES}.fastq.gz"
  head_out="$(curl -sSIL --retry 5 --retry-delay 5 --max-time 120 "$url" | tr -d '\r')"
  got_size="$(printf '%s\n' "$head_out" | grep -i '^content-length:' | tail -1 | awk '{print $2}')"
  got_lastmod="$(printf '%s\n' "$head_out" | grep -i '^last-modified:' | tail -1 | cut -d' ' -f2-)"
  if [[ "$got_size" != "$size" || "$got_lastmod" != "$lastmod" ]]; then
    echo "object changed upstream: $file size=$got_size (pinned $size) last-modified='$got_lastmod' (pinned '$lastmod')" >&2
    exit 1
  fi
  if [[ -f "$target" && "$(wc -c < "$target" | tr -d ' ')" == "$PREFIX_BYTES" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "[$(date -Is)] cache_hit $label"
  else
    rm -f "$target"
    # Liveness: a one-byte range request must answer 206.
    code="$(curl -sSL -r 0-0 -o /dev/null -w '%{http_code}' --max-time 60 "$url" || true)"
    [[ "$code" == "206" ]] || { echo "liveness check failed for $file: HTTP $code" >&2; exit 1; }
    echo "[$(date -Is)] fetch $label bytes=0-$((PREFIX_BYTES - 1)) of $size"
    fetch_prefix "$url" "$target"
  fi
  got_head="$(head -c "$HEAD_BYTES" "$target" | sha256sum | awk '{print $1}')"
  if [[ "$got_head" != "$head_sha" ]]; then
    echo "first 16 MiB of $file differ from the pinned sha256 ($got_head vs $head_sha)" >&2
    mv "$target" "$target.rejected"
    exit 1
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  echo "prefix_ok $label head16m_sha256=ok prefix_sha256=$sha"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$ordinal" "$label" "$flowcell" "$file" "$size" \
    "$(basename "$target")" "$PREFIX_BYTES" "$sha" >> "$INVENTORY_TSV.part"
done 3< "$SOURCES"
mv "$INVENTORY_TSV.part" "$INVENTORY_TSV"

# 3. Semantic validation: each prefix decodes as gzip FASTQ whose complete
#    records are well formed ONT Guppy reads of the expected flowcell sample.
DOWNLOAD_DIR="$DOWNLOAD_DIR" SCRIPTS="$RECIPE_DIR/scripts" PREFIX_BYTES="$PREFIX_BYTES" python3 -I -B - <<'PY'
import csv, os, sys
sys.path.insert(0, os.environ["SCRIPTS"])
import ont_fastq as of
ddir = os.environ["DOWNLOAD_DIR"]
prefix_bytes = int(os.environ["PREFIX_BYTES"])
rows = list(csv.DictReader(open(os.path.join(ddir, "prefix_inventory.tsv"), encoding="utf-8"), delimiter="\t"))
if len(rows) != 3:
    raise SystemExit(f"inventory has {len(rows)} rows")
for r in rows:
    path = os.path.join(ddir, r["prefix_file"])
    if os.path.getsize(path) != prefix_bytes:
        raise SystemExit(f"{path}: size != {prefix_bytes}")
    want_sample = "GM24185_" + r["ordinal"]  # upstream header spelling (sic)
    n = long_reads = 0
    qmin, qmax = 255, 0
    for ordinal, header, seq, plus, qual in of.iter_records(path):
        f = of.header_fields(header)
        sid = f.get("sampleid", "")
        if not (sid == want_sample or sid.startswith(want_sample + "_")):
            raise SystemExit(f"{r['prefix_file']} record {ordinal}: sampleid {sid!r} not {want_sample}")
        if "runid" not in f or "ch" not in f:
            raise SystemExit(f"{r['prefix_file']} record {ordinal}: not a Guppy ONT header: {header[:120]!r}")
        if qual:
            qmin = min(qmin, min(qual)); qmax = max(qmax, max(qual))
        n += 1
        long_reads += len(qual) >= 1000
        if n >= 2000:
            break
    if n < 2000 or long_reads < 300 or qmin < 33 or qmax > 126:
        raise SystemExit(f"{r['prefix_file']}: records={n} long={long_reads} qual_chars={qmin}..{qmax}")
    print(f"fastq_ok {r['sample_label']} first_records={n} long_reads={long_reads} phred={qmin-33}..{qmax-33}")
print("semantic_validation=ok files=3")
PY

total="$(du -cb "$DOWNLOAD_DIR"/* | tail -1 | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$total"
