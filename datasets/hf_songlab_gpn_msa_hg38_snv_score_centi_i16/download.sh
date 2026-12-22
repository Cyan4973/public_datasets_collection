#!/usr/bin/env bash
# Fetch the pinned GPN-MSA hg38 score resources:
#   - repo identity check via the HF tree API at commit cf1718a (LFS oid + size)
#   - scores.tsv.bgz.tbi (tabix index, sha256 = LFS oid), README.md (license card)
#   - refGene.txt.gz (UCSC hg38, auxiliary: re-derives the committed gene list)
#   - one HTTP byte range of scores.tsv.bgz per gene locus in genes.tsv
# The 37 GB scores file is never fetched whole. Every range is validated:
# complete CRC-checked BGZF members, well-formed rows with exactly 2-decimal
# scores, int16-fitting values, 3 alt rows per position, and a row past the
# gene end (proof the range covers the whole locus).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_songlab_gpn_msa_hg38_snv_score_centi_i16"
COMMIT="cf1718a926db35d078bcb08b9dcebc803494bf37"
REPO_URL="https://huggingface.co/datasets/songlab/gpn-msa-hg38-scores"
BASE="$REPO_URL/resolve/$COMMIT"
TREE_API="https://huggingface.co/api/datasets/songlab/gpn-msa-hg38-scores/tree/$COMMIT"
BGZ_URL="$BASE/scores.tsv.bgz"
BGZ_SIZE=37274961495
BGZ_OID="8ecfbc0553f5f91be1d06cc94b0185b09b45ed1d3f9229007dbaf29f0c41b4ef"
TBI_SIZE=2782844
TBI_SHA="6b5241c207be318d35746db54ec20662ba8ae0e63cb97bd44eab9a53f7deb445"
README_SHA="620b2be51eee87ec7c633f9086de20409c05d3aaca006aa5b7ddf8f79f5919a4"
REFGENE_URL="https://hgdownload.soe.ucsc.edu/goldenPath/hg38/database/refGene.txt.gz"
REFGENE_SIZE=8668756
REFGENE_SHA="58fbc18d60bcda5fd4635e71b99dffde09d6eb67995c7f9ded3af194eb789756"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/gpn.py"
GENES="$RECIPE_DIR/genes.tsv"
PINS="$RECIPE_DIR/range_sha256.tsv"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

sha_of() { sha256sum "$1" | cut -c1-64; }
size_of() { stat -c %s "$1"; }

python3 -I "$HELPER" selftest

# ------------------------------------------------------------ repo identity
tree_json="$(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 \
    --retry-all-errors --max-time 120 -A "$UA" "$TREE_API")"
printf '%s' "$tree_json" | python3 -I -c '
import json, sys
want = {"scores.tsv.bgz": (int(sys.argv[1]), sys.argv[2]), "scores.tsv.bgz.tbi": (int(sys.argv[3]), sys.argv[4])}
got = {e["path"]: (e.get("lfs", {}).get("size"), e.get("lfs", {}).get("oid")) for e in json.load(sys.stdin)}
for k, v in want.items():
    if got.get(k) != v:
        raise SystemExit(f"FATAL: {k} at pinned commit is {got.get(k)}, expected {v}")
print("tree_ok", {k: got[k][0] for k in want})
' "$BGZ_SIZE" "$BGZ_OID" "$TBI_SIZE" "$TBI_SHA"

head_out="$(curl --silent --show-error --head --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 60 -A "$UA" "$BGZ_URL" | tr -d '\r')"
linked_size="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="x-linked-size:"{v=$2} END{print v}')"
repo_commit="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="x-repo-commit:"{v=$2} END{print v}')"
if [ "$linked_size" != "$BGZ_SIZE" ] || [ "$repo_commit" != "$COMMIT" ]; then
  echo "FATAL: HEAD reports size '$linked_size' commit '$repo_commit', expected $BGZ_SIZE $COMMIT"
  exit 1
fi
echo "head_ok x-linked-size=$linked_size x-repo-commit=$repo_commit"

# ------------------------------------------------------------ small files
fetch_small() {  # url out size sha
  local url="$1" out="$2" size="$3" sha="$4"
  if [ -s "$out" ] && [ "$(sha_of "$out")" = "$sha" ]; then echo "cache_hit $(basename "$out")"; return 0; fi
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -A "$UA" -o "$out.part" "$url"
  if [ "$size" != "-" ] && [ "$(size_of "$out.part")" != "$size" ]; then
    echo "FATAL: $(basename "$out") size $(size_of "$out.part") != $size"; rm -f "$out.part"; exit 1
  fi
  if [ "$(sha_of "$out.part")" != "$sha" ]; then
    echo "FATAL: $(basename "$out") sha256 $(sha_of "$out.part") != $sha"; rm -f "$out.part"; exit 1
  fi
  mv "$out.part" "$out"
  echo "fetched $(basename "$out") bytes=$(size_of "$out")"
}
fetch_small "$BASE/scores.tsv.bgz.tbi" "$DOWNLOAD_DIR/scores.tsv.bgz.tbi" "$TBI_SIZE" "$TBI_SHA"
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" "-" "$README_SHA"
grep -q '^license: mit$' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README.md lacks 'license: mit'"; exit 1; }
fetch_small "$REFGENE_URL" "$DOWNLOAD_DIR/refGene.txt.gz" "$REFGENE_SIZE" "$REFGENE_SHA"

# The committed gene list and byte ranges must re-derive from the pinned inputs.
python3 -I "$RECIPE_DIR/discover.py" --check "$DOWNLOAD_DIR/refGene.txt.gz" \
    "$DOWNLOAD_DIR/scores.tsv.bgz.tbi" "$GENES"

# ------------------------------------------------------------ gene ranges
# Bounded byte range [start, start+len) accumulated in a .part file, resuming
# from the current .part size after any failure. -L follows the HF 302 to the
# Xet/CDN host; curl re-sends Range on the redirect. --max-filesize rejects a
# server that ignores Range and starts sending the whole 37 GB object.
fetch_range() {
  local start="$1" len="$2" out="$3"
  local part="$out.part" chunk="$out.chunk" have stalls=0
  if [ -s "$out" ] && [ "$(size_of "$out")" -eq "$len" ]; then
    echo "cache_hit $(basename "$out") bytes=$len"; return 0
  fi
  touch "$part"
  while :; do
    have="$(size_of "$part")"
    if [ "$have" -ge "$len" ]; then break; fi
    rm -f "$chunk"
    if curl --fail --silent --show-error --location --globoff \
         --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
         --max-filesize "$((len - have + 1))" \
         -r "$((start + have))-$((start + len - 1))" -A "$UA" -o "$chunk" "$BGZ_URL"; then
      :
    else
      echo "  WARN: ranged request failed at have=$have for $(basename "$out")"
    fi
    if [ -s "$chunk" ]; then cat "$chunk" >> "$part"; fi
    rm -f "$chunk"
    if [ "$(size_of "$part")" -eq "$have" ]; then
      stalls=$((stalls + 1))
      if [ "$stalls" -ge 10 ]; then
        echo "FATAL: no progress after $stalls attempts for $(basename "$out")"; exit 1
      fi
      sleep $((5 * stalls))
    else
      stalls=0
    fi
  done
  if [ "$(size_of "$part")" -ne "$len" ]; then
    echo "FATAL: $(basename "$out") has $(size_of "$part") bytes, expected $len (server ignored Range?)"
    rm -f "$part"; exit 1
  fi
  mv "$part" "$out"
  echo "fetched $(basename "$out") start=$start bytes=$len"
}

declare -A PIN
if [ -s "$PINS" ]; then
  while IFS=$'\t' read -r name sum; do
    [ "$name" = "range_file" ] && continue
    PIN["$name"]="$sum"
  done < "$PINS"
fi

SUMS="$DOWNLOAD_DIR/ranges.sha256"
: > "$SUMS.tmp"
n=0
total=0
while IFS=$'\t' read -r gene chrom start end _ntx lo _hi rstart rend; do
  [ "$gene" = "gene" ] && continue
  name="${chrom}_${start}_${end}_${gene}.bgzf"
  out="$DOWNLOAD_DIR/ranges/$name"
  len=$((rend - rstart))
  fetch_range "$rstart" "$len" "$out"
  if ! python3 -I "$HELPER" check-range "$out" "$lo" "$chrom" "$start" "$end"; then
    echo "FATAL: range validation failed for $gene ($chrom:$start-$end); removing $name"
    rm -f "$out"; exit 1
  fi
  sum="$(sha_of "$out")"
  if [ -n "${PIN[$name]:-}" ] && [ "${PIN[$name]}" != "$sum" ]; then
    echo "FATAL: sha256 of $name is $sum, pinned ${PIN[$name]}"; exit 1
  fi
  printf '%s\t%s\n' "$name" "$sum" >> "$SUMS.tmp"
  n=$((n + 1))
  total=$((total + len))
done < "$GENES"
mv "$SUMS.tmp" "$SUMS"

expected="$(($(wc -l < "$GENES") - 1))"
if [ "$n" -ne "$expected" ]; then
  echo "FATAL: fetched $n ranges, genes.tsv lists $expected"; exit 1
fi
echo "ranges=$n range_bytes=$total"
echo "total_download_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
