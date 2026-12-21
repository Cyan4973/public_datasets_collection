#!/usr/bin/env bash
# Fetch, from the pinned Hugging Face mirror of Zenodo 10.5281/zenodo.17512415,
# only the Parquet footer of output_IMAS_test.parquet and the column chunks
# listed in chunks.tsv (HTTP range requests); plus the mirror README and the
# DataCite license record. Every payload is validated semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_qualikiz_imas_jet_linear_growth_rate_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

HF_REPO="https://huggingface.co/datasets/Zenodo-ML/IMAS-QuaLiKiz-v2.6.2-JET-Plasma-Profile-Instability-Spectra"
HF_REV="f80b0c96028c2194695770327027451c95132815"
PARQUET_URL="$HF_REPO/resolve/$HF_REV/output_IMAS_test.parquet"
FILE_SIZE=2091748753
FOOTER_TAIL_BYTES=457331
FOOTER_TAIL_SHA256="c1a3caef403bf3f57d9b913e09c25c70b3394d14d92cc9982742c39319e46785"
README_SHA256="685ee6554404f565ace7fbf210d885995659126efae179cb878e0a2623e54d24"
README_BYTES=2710
DATACITE_URL="https://api.datacite.org/dois/10.5281/zenodo.17512415"
UA="openzl-public-datasets-qualikiz/1.0"
PLAN="$RECIPE_DIR/chunks.tsv"
PY=(python3 -I -B "$RECIPE_DIR/scripts/qlk.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() {  # url output max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --max-time 180 --max-filesize "$3" \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# Range fetch [offset, offset+length) of the pinned Parquet file into $out,
# resuming a partial .part by requesting only the missing tail. Each attempt
# must answer HTTP 206 with the exact Content-Range; --max-filesize stops a
# server that ignores the Range header from streaming the whole 2 GB file.
fetch_range() {  # offset length out
  local off="$1" len="$2" out="$3"
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$len" ]]; then
    return 0
  fi
  rm -f "$out"
  local attempt=0 have seg code
  seg="$out.seg"
  while :; do
    have=0
    [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
    if (( have > len )); then rm -f "$out.part"; have=0; fi
    (( have == len )) && break
    attempt=$((attempt + 1))
    if (( attempt > 10 )); then
      echo "FATAL: giving up on $(basename "$out") at $have/$len bytes" >&2
      exit 1
    fi
    local a=$((off + have)) b=$((off + len - 1))
    rm -f "$seg"
    local rc=0
    code="$(curl --fail --location --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
      --max-filesize $((len - have + 4096)) \
      --range "$a-$b" --user-agent "$UA" \
      --write-out '%{http_code}' --output "$seg" "$PARQUET_URL" < /dev/null)" || rc=$?
    # A 206 body (complete, or cut short by a stall) is exactly the bytes from
    # offset $a onward, so it can be appended; anything else is discarded.
    if [[ "$code" == "206" && -f "$seg" ]]; then
      cat "$seg" >> "$out.part"
    else
      echo "HTTP ${code:-none} (curl exit $rc) for $(basename "$out") range $a-$b; discarding segment"
    fi
    (( rc == 0 )) || echo "curl exit=$rc for $(basename "$out") at $(stat -c %s "$out.part" 2>/dev/null || echo 0)/$len bytes; resuming"
    rm -f "$seg"
  done
  mv "$out.part" "$out"
}

# 1. License evidence: DataCite record of the original Zenodo deposit.
datacite="$DOWNLOAD_DIR/datacite_10.5281_zenodo.17512415.json"
small_get "$DATACITE_URL" "$datacite" 2000000
python3 -I - "$datacite" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["data"]["attributes"]
assert a["doi"].lower() == "10.5281/zenodo.17512415", a["doi"]
rights = [r.get("rightsIdentifier", "").lower() for r in a.get("rightsList", [])]
assert "cc-by-4.0" in rights, f"license not CC-BY-4.0: {a.get('rightsList')}"
title = a["titles"][0]["title"]
assert "QuaLiKiz-v2.6.2" in title and "JET" in title, title
print(f"datacite_ok doi={a['doi']} rights={rights} title={title!r}")
PY

# 2. Mirror README at the pinned revision (hash-pinned). Its YAML header says
#    'license: other'; the body records the original CC BY 4.0 and the DOI.
readme="$DOWNLOAD_DIR/README.hf.md"
small_get "$HF_REPO/resolve/$HF_REV/README.md" "$readme" 100000
[[ "$(stat -c %s "$readme")" == "$README_BYTES" ]] || { echo "FATAL: README size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$README_SHA256" "$readme" | sha256sum --check --status \
  || { echo "FATAL: README sha256 mismatch" >&2; exit 1; }
grep -q 'Original License:\*\* cc-by-4.0' "$readme" || { echo "FATAL: README lacks original cc-by-4.0" >&2; exit 1; }
grep -q '10.5281/zenodo.17512415' "$readme" || { echo "FATAL: README lacks the Zenodo DOI" >&2; exit 1; }
echo "readme_ok sha256=$README_SHA256"

# 3. Parquet footer (last 457,331 bytes: FileMetaData + length + PAR1),
#    hash-pinned, then structurally checked against the pinned chunk plan.
footer="$DOWNLOAD_DIR/output_IMAS_test.footer.bin"
fetch_range $((FILE_SIZE - FOOTER_TAIL_BYTES)) "$FOOTER_TAIL_BYTES" "$footer"
if ! printf '%s  %s\n' "$FOOTER_TAIL_SHA256" "$footer" | sha256sum --check --status; then
  echo "FATAL: footer sha256 mismatch; removing" >&2
  rm -f "$footer"
  exit 1
fi
"${PY[@]}" check-footer --footer "$footer" --plan "$PLAN"

# 4. Selected column chunks; each is fully decoded (page walk, ZSTD sizes,
#    value count, no nulls; evaluation alignment for the index column).
n=0
while IFS=$'\t' read -r rg col off len unc nval purpose name; do
  [[ "$rg" == "row_group" || -z "$rg" ]] && continue
  out="$DOWNLOAD_DIR/$name"
  fetch_range "$off" "$len" "$out"
  if ! "${PY[@]}" check-chunk --file "$out" --plan "$PLAN" < /dev/null; then
    echo "FATAL: $name failed semantic validation; removing" >&2
    rm -f "$out"
    exit 1
  fi
  n=$((n + 1))
done < "$PLAN"

echo "[$(date -Is)] download done dataset=$DATASET_ID chunks=$n bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
