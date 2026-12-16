#!/usr/bin/env bash
# Download the pinned inputs of aemo_nem_fpp_bess_4s_measured_mw_f32:
#   1. three small AEMO MMSDM 2026-11 registration tables (DUDETAILSUMMARY,
#      DUALLOC, GENUNITS) used to pin the BESS DUID list (scripts/registration.tsv);
#   2. 38 nested daily FPPMW / FPPMW_2 members (trading days 2026-11-14 ..
#      2026-12-02, both half-days), range-fetched out of six weekly
#      ARCHIVE/FPPDAILY zips at the offsets pinned in scripts/members.tsv
#      (resolved by discover.sh from each weekly zip's central directory).
# Every member is fully stream-inflated and semantically validated before it
# is kept. Resumable: partial members continue from their current length.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="aemo_nem_fpp_bess_4s_measured_mw_f32"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
REG_DIR="$DOWNLOAD_DIR/registration"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-aemo-fpp/1.0"
BASE="https://nemweb.com.au/Reports/ARCHIVE/FPPDAILY"
mkdir -p "$MEMBER_DIR" "$REG_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first weekly archive.
first_weekly="$(awk -F'\t' '!/^#/ {print $3; exit}' "$RECIPE_DIR/scripts/members.tsv")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/$first_weekly"

# 1. Registration tables (small; full GET, pinned size + sha256).
while IFS=$'\t' read -r rid table size sha url; do
  case "$rid" in ''|'#'*) continue ;; esac
  dest="$REG_DIR/PUBLIC_ARCHIVE_${table}_FILE01_202611010000.zip"
  if [ ! -f "$dest" ] || [ "$(stat -c %s "$dest")" != "$size" ]; then
    curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" --output "$dest.part" "$url"
    mv "$dest.part" "$dest"
  fi
  [ "$(stat -c %s "$dest")" = "$size" ] || { echo "FATAL: $table size mismatch" >&2; exit 1; }
  printf '%s  %s\n' "$sha" "$dest" | sha256sum --check --status \
    || { echo "FATAL: $table sha256 mismatch (AEMO republished?)" >&2; exit 1; }
  echo "registration ok table=$table bytes=$size"
done < "$RECIPE_DIR/scripts/registration.tsv"

# Semantic check: the pinned tables must re-derive the frozen BESS DUID list.
python3 -I "$RECIPE_DIR/scripts/derive_bess.py" \
  "$REG_DIR/PUBLIC_ARCHIVE_DUDETAILSUMMARY_FILE01_202611010000.zip" \
  "$REG_DIR/PUBLIC_ARCHIVE_DUALLOC_FILE01_202611010000.zip" \
  "$REG_DIR/PUBLIC_ARCHIVE_GENUNITS_FILE01_202611010000.zip" > "$REG_DIR/bess_duids.derived.txt"
if ! diff -q <(grep -v '^#' "$RECIPE_DIR/scripts/bess_duids.txt") "$REG_DIR/bess_duids.derived.txt" >/dev/null; then
  echo "FATAL: derived BESS DUID list differs from scripts/bess_duids.txt" >&2
  exit 1
fi

# 2. Nested daily members: range GET [offset, offset+range_len) with manual resume.
fetch_range() { # url start len dest
  local url="$1" start="$2" len="$3" dest="$4" have code attempt=0
  while :; do
    have=0; [ -f "$dest" ] && have="$(stat -c %s "$dest")"
    if [ "$have" -gt "$len" ]; then rm -f "$dest"; have=0; fi
    [ "$have" = "$len" ] && return 0
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 30 ]; then echo "FATAL: giving up on $dest after 30 attempts" >&2; return 1; fi
    rm -f "$dest.chunk"
    code="$(curl --silent --show-error --location \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --range "$((start + have))-$((start + len - 1))" \
      --output "$dest.chunk" --write-out '%{http_code}' "$url" || true)"
    if [ "$code" = "206" ] && [ -s "$dest.chunk" ]; then
      cat "$dest.chunk" >> "$dest"
    elif [ "$code" = "200" ]; then
      echo "FATAL: server ignored the byte range for $url" >&2; rm -f "$dest.chunk"; return 1
    else
      echo "retry attempt=$attempt http=$code have=$have/$len" >&2; sleep 5
    fi
    rm -f "$dest.chunk"
  done
}

n=0
total=0
while IFS=$'\t' read -r fdate half weekly wsize member offset rlen crc isize dsize; do
  case "$fdate" in ''|'#'*) continue ;; esac
  dest="$MEMBER_DIR/${member%.zip}.zipentry"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$rlen" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $fdate $half $member"
  else
    rm -f "$dest"
    echo "fetch $fdate $half $member offset=$offset len=$rlen from $weekly"
    fetch_range "$BASE/$weekly" "$offset" "$rlen" "$dest.part"
    if ! python3 -I "$RECIPE_DIR/scripts/validate_member.py" "$dest.part" "$member" "$crc" "$isize" "$fdate" "$half"; then
      echo "FATAL: $member failed semantic validation" >&2
      mv "$dest.part" "$dest.invalid"
      exit 1
    fi
    mv "$dest.part" "$dest"
  fi
  n=$((n + 1))
  total=$((total + rlen))
done < "$RECIPE_DIR/scripts/members.tsv"

( cd "$DOWNLOAD_DIR" && sha256sum registration/*.zip members/*.zipentry > SHA256SUMS )
echo "members=$n member_bytes=$total sha256s=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
