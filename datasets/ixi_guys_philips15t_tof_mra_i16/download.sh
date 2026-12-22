#!/usr/bin/env bash
# Range-fetch 18 pinned Guys TOF-MRA members out of the 12.4 GB IXI-MRA.tar.
# Never downloads the whole tar: each member is fetched with HTTP byte ranges
# at the offsets recorded in selection.tsv (pinned by scripts/discover_tar.py).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
ID="ixi_guys_philips15t_tof_mra_i16"
DL="$DATA_DIR/downloads/$ID"
LOG_DIR="$DATA_DIR/logs/$ID"
TAR_URL="https://biomedic.doc.ic.ac.uk/brain-development/downloads/IXI/IXI-MRA.tar"
PAGE_URL="https://brain-development.org/ixi-dataset/"
TAR_SIZE=12377712640
TAR_ETAG='"2e1c4e800-504d8ae7e6cfa"'
UA="openzl-public-datasets-ixi-mra/1.0"
PY="python3 -I $RECIPE_DIR/scripts/ixi_mra.py"

mkdir -p "$DL/members" "$DL/tar_headers" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start id=$ID"

# 1. License page: must still carry the CC BY-SA 3.0 statement and the MRA link.
curl -sS -fL --retry 5 --retry-delay 5 --max-time 120 --max-filesize 5000000 -A "$UA" \
  -o "$DL/ixi_dataset_page.html.part" "$PAGE_URL"
mv "$DL/ixi_dataset_page.html.part" "$DL/ixi_dataset_page.html"
grep -q 'CC BY-SA 3.0' "$DL/ixi_dataset_page.html" || { echo "license statement missing" >&2; exit 1; }
grep -q 'creativecommons.org/licenses/by-sa/3.0' "$DL/ixi_dataset_page.html" || { echo "license link missing" >&2; exit 1; }
grep -q 'IXI-MRA.tar' "$DL/ixi_dataset_page.html" || { echo "IXI-MRA.tar link missing" >&2; exit 1; }
echo "license page ok (CC BY-SA 3.0)"

# 2. Pin the tar object: exact length and ETag (offsets are only valid for this object).
curl -sS -fIL --retry 5 --retry-delay 5 --max-time 60 -A "$UA" "$TAR_URL" > "$DL/tar_head.txt"
len="$(grep -i '^content-length:' "$DL/tar_head.txt" | tail -1 | tr -d '\r' | awk '{print $2}')"
etag="$(grep -i '^etag:' "$DL/tar_head.txt" | tail -1 | tr -d '\r' | cut -d' ' -f2-)"
grep -qi '^accept-ranges: *bytes' "$DL/tar_head.txt" || { echo "server no longer advertises byte ranges" >&2; exit 1; }
[[ "$len" == "$TAR_SIZE" ]] || { echo "tar length changed: $len" >&2; exit 1; }
[[ "$etag" == "$TAR_ETAG" ]] || { echo "tar ETag changed: $etag" >&2; exit 1; }
echo "tar object pinned length=$len etag=$etag"

# Resumable byte-range fetch: append 206 chunks to <out>.part until complete.
fetch_range() {
  local start="$1" len="$2" out="$3"
  local part="$out.part" chunk="$out.chunk" have code attempt
  for attempt in $(seq 1 30); do
    have=0; [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > len )); then rm -f "$part"; have=0; fi
    (( have == len )) && break
    rm -f "$chunk"
    code="$(curl -sS -fL -A "$UA" --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize $(( len - have )) -r "$(( start + have ))-$(( start + len - 1 ))" \
      -o "$chunk" -w '%{http_code}' "$TAR_URL" || true)"
    if [[ "$code" == "206" && -f "$chunk" ]]; then
      cat "$chunk" >> "$part"
    else
      echo "  attempt $attempt: http=$code, retrying" >&2
      sleep $(( attempt < 6 ? attempt * 5 : 30 ))
    fi
    rm -f "$chunk"
  done
  have=0; [[ -f "$part" ]] && have="$(stat -c %s "$part")"
  (( have == len )) || { echo "range fetch incomplete for $out ($have/$len)" >&2; exit 1; }
  mv "$part" "$out"
}

# 3. Members.
count=0; total=0
ACQ="$DL/acquisition.jsonl.part"; : > "$ACQ"
while IFS=$'\t' read -r -u 3 name subject session hoff doff size mtime sha; do
  [[ "$name" == "name" ]] && continue
  hdr="$DL/tar_headers/$name.hdr"
  if [[ ! -f "$hdr" ]] || ! $PY check-tarhdr "$hdr" "$name" "$size" >/dev/null 2>&1; then
    rm -f "$hdr"
    fetch_range "$hoff" 512 "$hdr"
  fi
  $PY check-tarhdr "$hdr" "$name" "$size"
  member="$DL/members/$name"
  if [[ -f "$member" ]] && $PY validate-member "$member" "$size" "$sha" >> "$ACQ" 2>/dev/null; then
    echo "validated existing $name"
  else
    rm -f "$member"
    echo "fetch $name subject=$subject session=$session offset=$doff bytes=$size"
    fetch_range "$doff" "$size" "$member"
    if ! $PY validate-member "$member" "$size" "$sha" >> "$ACQ"; then
      echo "semantic validation failed: $name" >&2
      mv "$member" "$member.invalid"
      exit 1
    fi
  fi
  count=$((count + 1)); total=$((total + size))
done 3< "$RECIPE_DIR/selection.tsv"

[[ "$count" -eq 18 && "$total" -eq 266483107 ]] || { echo "aggregate mismatch count=$count bytes=$total" >&2; exit 1; }
mv "$ACQ" "$DL/acquisition.jsonl"
echo "[$(date -Is)] download done members=$count compressed_bytes=$total"
