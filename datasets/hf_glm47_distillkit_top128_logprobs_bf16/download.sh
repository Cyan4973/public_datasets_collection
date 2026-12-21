#!/usr/bin/env bash
# Fetch only the pinned byte ranges needed from two DistillKit GLM-4.7 logits
# Parquet files: the footer, plus bytes [0, end of the compressed_logprobs column
# chunk), which hold the PAR1 magic, the small input_ids chunk (used only to
# cross-check positions per row) and the compressed_logprobs chunk. The 160+ MB
# bytepacked_indices chunk (token ids) is never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="hf_glm47_distillkit_top128_logprobs_bf16"
DL="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
RES="$RECIPE_DIR/scripts/resources.json"
CHECK="$RECIPE_DIR/scripts/check_download.py"
REV="d8745d8b080f5737bfd27cb0eabaf9c5259fd148"
BASE="https://huggingface.co/datasets/JackBinary/GLM-4.7-358B-logits"
UA="openzl-public-datasets-glm47-logprobs/1.0"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

python3 -I "$RECIPE_DIR/scripts/selftest_glmpq.py"

# ---- small pinned files (card = license evidence, compression config) -------
fetch_small() {  # name local size sha256
  local name="$1" out="$DL/$2" size="$3" sha="$4"
  if [ -s "$out" ] && printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "cache_hit $name"
    return
  fi
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 100000 --user-agent "$UA" \
    --output "$out.part" "$BASE/raw/$REV/$name"
  local got
  got="$(wc -c < "$out.part" | tr -d ' ')"
  [ "$got" = "$size" ] || { echo "FATAL: $name size $got != $size" >&2; exit 1; }
  printf '%s  %s\n' "$sha" "$out.part" | sha256sum --check --status \
    || { echo "FATAL: $name SHA-256 mismatch" >&2; exit 1; }
  mv "$out.part" "$out"
  echo "fetched $name bytes=$size sha256=$sha"
}
fetch_small README.md dataset_card.md 1096 204c81b12c57890b0a332b9b61bbffc2b1891abefd10c932512c27fd6238e33f
fetch_small compression_config.yaml compression_config.yaml 175 344b8ce57e0f011c74a8d30f79299b0bd3ab6721b3704ba645851bbe651accb6
python3 -I "$CHECK" card "$DL/dataset_card.md" "$DL/compression_config.yaml"

# ---- helpers ------------------------------------------------------------------
check_lfs_identity() {  # name size lfs_sha256
  local name="$1" size="$2" oid="$3" hdr
  hdr="$(curl --silent --show-error --head --max-time 60 --retry 5 --retry-delay 3 \
    --user-agent "$UA" "$BASE/resolve/$REV/$name" | tr -d '\r')"
  echo "$hdr" | grep -qi "^x-repo-commit: $REV\$" \
    || { echo "FATAL: $name: revision header mismatch" >&2; echo "$hdr" >&2; exit 1; }
  echo "$hdr" | grep -qi "^x-linked-size: $size\$" \
    || { echo "FATAL: $name: LFS size changed" >&2; echo "$hdr" >&2; exit 1; }
  echo "$hdr" | grep -qi "^x-linked-etag: \"$oid\"\$" \
    || { echo "FATAL: $name: LFS sha256 changed" >&2; echo "$hdr" >&2; exit 1; }
  echo "lfs_identity=ok file=$name size=$size lfs_sha256=$oid"
}

last_status_ok() {  # header_file from to total -> 0 when the final response is the exact 206
  python3 -I - "$1" "$2" "$3" "$4" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="iso-8859-1").read()
blocks = [b for b in re.split(r"(?=^HTTP/)", text, flags=re.M) if b.strip()]
final = blocks[-1] if blocks else ""
st = re.search(r"^HTTP/\S+\s+(\d+)", final, re.M)
cr = re.search(r"^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)", final, re.I | re.M)
ok = st and st.group(1) == "206" and cr and tuple(map(int, cr.groups())) == tuple(map(int, sys.argv[2:5]))
sys.exit(0 if ok else 1)
PY
}

fetch_range() {  # name start end_inclusive total out  (resumable: appends verified segments)
  local name="$1" start="$2" end="$3" total="$4" out="$5"
  local want=$((end - start + 1)) cur from attempt=0
  touch "$out.part"
  while :; do
    cur="$(wc -c < "$out.part" | tr -d ' ')"
    [ "$cur" -lt "$want" ] || break
    attempt=$((attempt + 1))
    [ "$attempt" -le 40 ] || { echo "FATAL: $name: too many range attempts" >&2; exit 1; }
    from=$((start + cur))
    rm -f "$out.seg" "$out.hdr"
    set +e
    curl --fail --location --silent --show-error \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --user-agent "$UA" --range "$from-$end" \
      --dump-header "$out.hdr" --output "$out.seg" "$BASE/resolve/$REV/$name"
    rc=$?
    set -e
    if [ -s "$out.hdr" ] && last_status_ok "$out.hdr" "$from" "$end" "$total"; then
      if [ -s "$out.seg" ]; then
        cat "$out.seg" >> "$out.part"
      fi
    else
      echo "warn: $name attempt $attempt: no exact 206 for $from-$end (curl rc=$rc); retrying" >&2
      sleep 5
      continue
    fi
    [ "$rc" = 0 ] || { echo "warn: $name attempt $attempt: curl rc=$rc after $(wc -c < "$out.seg" | tr -d ' ') bytes; resuming" >&2; sleep 5; }
  done
  rm -f "$out.seg" "$out.hdr"
  cur="$(wc -c < "$out.part" | tr -d ' ')"
  [ "$cur" = "$want" ] || { echo "FATAL: $name: range has $cur bytes, expected $want" >&2; rm -f "$out.part"; exit 1; }
}

# ---- parquet ranges -------------------------------------------------------------
mapfile -t ROWS < <(python3 -I - "$RES" <<'PY'
import json, sys
for f in json.load(open(sys.argv[1]))["parquet_files"]:
    print(f["name"], f["size"], f["lfs_sha256"], f["footer_len"], f["range_end_exclusive"])
PY
)

for row in "${ROWS[@]}"; do
  read -r name size oid flen rend <<< "$row"
  stem="${name%.parquet}"
  tail_file="$DL/$stem.footer.bin"
  range_file="$DL/$stem.range_0_logprobs_end.bin"
  check_lfs_identity "$name" "$size" "$oid"

  if [ -s "$tail_file" ] && python3 -I "$CHECK" footer "$RES" "$name" "$tail_file" >/dev/null 2>&1; then
    echo "cache_hit footer $name"
  else
    rm -f "$tail_file" "$tail_file.part"
    fetch_range "$name" $((size - flen - 8)) $((size - 1)) "$size" "$tail_file"
    mv "$tail_file.part" "$tail_file"
  fi
  python3 -I "$CHECK" footer "$RES" "$name" "$tail_file"

  if [ -s "$range_file" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit range $name"
  else
    [ "${FORCE_DOWNLOAD:-0}" != "1" ] || rm -f "$range_file" "$range_file.part"
    fetch_range "$name" 0 $((rend - 1)) "$size" "$range_file"
    mv "$range_file.part" "$range_file"
  fi
  if ! python3 -I "$CHECK" range "$RES" "$name" "$tail_file" "$range_file"; then
    echo "FATAL: $name range failed validation; removing it so a re-run refetches" >&2
    rm -f "$range_file" "$range_file.sha256"
    exit 1
  fi
done

du -cb "$DL"/* | tail -n 1 | sed 's/^/download_total_bytes=/'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
