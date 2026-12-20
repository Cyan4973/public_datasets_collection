#!/usr/bin/env bash
# Fetch one fixed 64 MiB byte-range prefix of each of the two unaligned
# PacBio Revio hifi_reads BAMs (one per SMRT cell) of the NIST Genome in a
# Bottle HG002 PacBio_HiFi-Revio_20231031 release, plus the release README
# (NIST data license), checksums.md5 and the GIAB AWS Open Data registry
# entry (license evidence). The aligned 48x BAMs are never touched.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg002_pacbio_revio_hifi_binned_qv_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE_URL="https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/PacBio_HiFi-Revio_20231031"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/giab.yaml"
SOURCES="$RECIPE_DIR/scripts/sources.tsv"
# Fixed prefix per BAM: bytes 0..67108863 (64 MiB). 2 x 64 MiB = 134,217,728 bytes.
PREFIX_BYTES=67108864
EXPECTED_FILES=2

small_get() {
  # small_get URL TARGET MAXBYTES
  curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --max-filesize "$3" -o "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. License evidence and whole-object checksums.
small_get "$BASE_URL/README_HG002-PacBio-Revio.md" "$DOWNLOAD_DIR/README_HG002-PacBio-Revio.md" 200000
small_get "$BASE_URL/checksums.md5" "$DOWNLOAD_DIR/checksums.md5" 100000
small_get "$REGISTRY_URL" "$DOWNLOAD_DIR/giab.yaml" 1000000
README="$DOWNLOAD_DIR/README_HG002-PacBio-Revio.md"
grep -q "NIST Data Use Policy" "$README" || { echo "README lacks the NIST Data Use Policy section" >&2; exit 1; }
grep -q "You may improve, modify, and create derivative works of the data or any portion of the data, and you may copy and distribute such modifications or works" "$README" \
  || { echo "README no longer grants derivative works / redistribution" >&2; exit 1; }
grep -q "title 17 United States Code Section 105" "$README" || { echo "README lacks the 17 USC 105 statement" >&2; exit 1; }
grep -q "PacBio Revio System" "$README" || { echo "README does not describe a Revio run" >&2; exit 1; }
grep -q "There are no restrictions on the use of this data" "$DOWNLOAD_DIR/giab.yaml" \
  || { echo "GIAB registry entry no longer states 'no restrictions'" >&2; exit 1; }
grep -q "National Institute of Standards and Technology" "$DOWNLOAD_DIR/giab.yaml" \
  || { echo "GIAB registry entry is no longer managed by NIST" >&2; exit 1; }
echo "license_check=ok NIST data use policy (17 USC 105; derivative works and redistribution permitted) + GIAB registry 'no restrictions'"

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
    if grep -qiE "^content-range: bytes $have-" "$headers" 2>/dev/null && (( got <= want )); then
      if (( got > 0 )); then cat "$chunk" >> "$part"; fi
    else
      echo "response is not a 206 at offset $have (rc=$rc); discarding $got bytes" >&2
    fi
    rm -f "$chunk" "$headers"
    if (( rc != 0 )); then sleep 5; fi
  done
  mv "$part" "$target"
}

# 2. Per BAM: pin the full object (md5 listed in checksums.md5, HEAD size and
#    Last-Modified), then fetch its prefix.
INVENTORY_TSV="$DOWNLOAD_DIR/prefix_inventory.tsv"
printf 'ordinal\tmovie\tfile_name\tfull_size_bytes\tlast_modified\tmd5\tprefix_file\tprefix_bytes\tprefix_sha256\n' > "$INVENTORY_TSV.part"
while IFS=$'\t' read -r ordinal movie fname size lastmod md5 pinned_sha <&3; do
  [[ "$ordinal" == "ordinal" ]] && continue
  url="$BASE_URL/$fname"
  grep -qE "^$md5  $fname\$" "$DOWNLOAD_DIR/checksums.md5" \
    || { echo "checksums.md5 no longer lists $md5 for $fname" >&2; exit 1; }
  head_out="$(curl -sSIL --retry 5 --retry-delay 5 --max-time 120 "$url" | tr -d '\r')"
  got_size="$(printf '%s\n' "$head_out" | grep -i '^content-length:' | tail -1 | awk '{print $2}')"
  got_lm="$(printf '%s\n' "$head_out" | grep -i '^last-modified:' | tail -1 | sed -e 's/^[^:]*: *//')"
  if [[ "$got_size" != "$size" || "$got_lm" != "$lastmod" ]]; then
    echo "object changed upstream: $fname size=$got_size (pinned $size) last-modified='$got_lm' (pinned '$lastmod')" >&2
    exit 1
  fi
  target="$DOWNLOAD_DIR/${ordinal}_${movie}.hifi_reads.prefix_${PREFIX_BYTES}.bam"
  if [[ -f "$target" && "$(wc -c < "$target" | tr -d ' ')" == "$PREFIX_BYTES" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "[$(date -Is)] cache_hit $ordinal $movie"
  else
    # Liveness: a one-byte range request must answer 206.
    code="$(curl -sSL -r 0-0 -o /dev/null -w '%{http_code}' --max-time 60 "$url" || true)"
    [[ "$code" == "206" ]] || { echo "liveness check failed for $fname: HTTP $code" >&2; exit 1; }
    echo "[$(date -Is)] fetch $ordinal $movie bytes=0-$((PREFIX_BYTES - 1))"
    fetch_prefix "$url" "$target"
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  [[ "$pinned_sha" == "-" ]] && pinned_sha=""
  if [[ -n "$pinned_sha" && "$sha" != "$pinned_sha" ]]; then
    echo "prefix sha256 mismatch for $fname: $sha (pinned $pinned_sha)" >&2
    mv "$target" "$target.bad"
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$ordinal" "$movie" "$fname" "$size" "$lastmod" "$md5" \
    "$(basename "$target")" "$PREFIX_BYTES" "$sha" >> "$INVENTORY_TSV.part"
  echo "prefix_ok $ordinal $movie sha256=$sha pinned=${pinned_sha:-none}"
done 3< "$SOURCES"
mv "$INVENTORY_TSV.part" "$INVENTORY_TSV"

# 3. Semantic validation: every prefix is a BGZF BAM whose header matches the
#    regime contract and whose first records are unaligned HiFi reads with
#    QUAL on the 7-level Revio lattice.
DOWNLOAD_DIR="$DOWNLOAD_DIR" SCRIPTS="$RECIPE_DIR/scripts" PREFIX_BYTES="$PREFIX_BYTES" python3 -I -B - <<'PY'
import csv, os, sys
sys.path.insert(0, os.environ["SCRIPTS"])
import revio_bam as rb
ddir = os.environ["DOWNLOAD_DIR"]
prefix_bytes = int(os.environ["PREFIX_BYTES"])
rows = list(csv.DictReader(open(os.path.join(ddir, "prefix_inventory.tsv"), encoding="utf-8"), delimiter="\t"))
if len(rows) != 2:
    raise SystemExit(f"inventory has {len(rows)} rows, expected 2")
for r in rows:
    path = os.path.join(ddir, r["prefix_file"])
    with open(path, "rb") as fh:
        head = fh.read(2 * 1024 * 1024)
    if os.path.getsize(path) != prefix_bytes:
        raise SystemExit(f"{path}: size {os.path.getsize(path)} != {prefix_bytes}")
    rd = rb.BamPrefixReader(head)
    text = rd.read_header()
    problems = rb.header_problems(text, r["movie"])
    if rd.references:
        problems.append(f"{len(rd.references)} reference sequences (expected an unaligned BAM)")
    if problems:
        raise SystemExit(f"{r['ordinal']} {r['movie']}: header outside the contract: {problems}")
    n = 0
    for rec in rd.records():
        if rec["flag"] != 4 or rec["ref_id"] != -1:
            raise SystemExit(f"{r['ordinal']} record {n}: not unaligned (flag {rec['flag']})")
        if rec["l_seq"] <= 0 or len(rec["qual"]) != rec["l_seq"]:
            raise SystemExit(f"{r['ordinal']} record {n}: bad QUAL length")
        if rec["qual"].count(0xFF) != len(rec["qual"]) and rb.off_lattice_bytes(rec["qual"]):
            raise SystemExit(f"{r['ordinal']} record {n}: QUAL value off the Revio lattice {rb.QV_LATTICE}")
        n += 1
    if n < 20:
        raise SystemExit(f"{r['ordinal']}: only {n} complete records in the first 2 MiB")
    print(f"bam_ok {r['ordinal']} {r['movie']} first2MiB_records={n} sha256={r['prefix_sha256'][:16]}")
print(f"semantic_validation=ok files={len(rows)}")
PY

total="$(du -cb "$DOWNLOAD_DIR"/*.bam | tail -1 | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID prefix_bytes_total=$total"
