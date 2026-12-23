#!/usr/bin/env bash
# Download the pinned inputs of aemo_nem_next_day_offer_sparse_maxavail_mw_u16:
# 96 nested daily Next_Day_Offer_Energy_SPARSE zips (trading days 01, 04, 08,
# 11, 15, 18, 22, 25 of each month 2025-11 .. 2026-10; 630,447,950 bytes),
# range-fetched out of the 12 monthly ARCHIVE zips at the offsets pinned in scripts/members.tsv (resolved
# by discover.sh from each outer zip's central directory, 2026-12-23).
# Every member is fully stream-inflated and semantically validated before it
# is kept. Invalid members are set aside (*.invalid) and reported together at
# the end, so one run surfaces every problem. Resumable: partial members
# continue from their current length.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="aemo_nem_next_day_offer_sparse_maxavail_mw_u16"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-aemo-offer/1.0"
BASE="https://nemweb.com.au/Reports/ARCHIVE/Next_Day_Offer_Energy_SPARSE"
MEMBERS="$RECIPE_DIR/scripts/members.tsv"
mkdir -p "$MEMBER_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first outer archive.
first_outer="$(awk -F'\t' '!/^#/ {print $2; exit}' "$MEMBERS")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/$first_outer"

# Outer zips must still have the pinned total size (a republished archive
# would shift member offsets).
declare -A checked=()
while IFS=$'\t' read -r tdate outer osize _rest; do
  case "$tdate" in ''|'#'*) continue ;; esac
  [ -n "${checked[$outer]:-}" ] && continue
  total="$(curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
    --user-agent "$UA" --output /dev/null --dump-header - "$BASE/$outer" \
    | tr -d '\r' | awk -F/ 'tolower($0) ~ /^content-range:/ {print $NF}' | tail -1)"
  if [ "$total" != "$osize" ]; then
    echo "FATAL: $outer total size '$total' != pinned $osize (archive republished; rerun discover.sh)" >&2
    exit 1
  fi
  checked[$outer]=1
  echo "outer ok $outer bytes=$osize"
done < "$MEMBERS"

# Range GET [offset, offset+range_len) with manual resume.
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
failed=()
while IFS=$'\t' read -r tdate outer osize member offset rlen crc isize dsize; do
  case "$tdate" in ''|'#'*) continue ;; esac
  dest="$MEMBER_DIR/${member%.zip}.zipentry"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$rlen" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $tdate $member"
  else
    rm -f "$dest" "$dest.invalid"
    echo "fetch $tdate $member offset=$offset len=$rlen from $outer"
    fetch_range "$BASE/$outer" "$offset" "$rlen" "$dest.part"
    if python3 -I "$RECIPE_DIR/scripts/validate_member.py" "$dest.part" "$member" "$crc" "$isize" "$tdate"; then
      mv "$dest.part" "$dest"
    else
      echo "ERROR: $member failed semantic validation (kept as .invalid)" >&2
      mv "$dest.part" "$dest.invalid"
      failed+=("$tdate")
      continue
    fi
  fi
  n=$((n + 1))
  total=$((total + rlen))
done < "$MEMBERS"

if [ "${#failed[@]}" -gt 0 ]; then
  echo "FATAL: ${#failed[@]} member(s) failed validation: ${failed[*]}" >&2
  exit 1
fi
( cd "$DOWNLOAD_DIR" && sha256sum members/*.zipentry > SHA256SUMS )
echo "members=$n member_bytes=$total sha256s=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
