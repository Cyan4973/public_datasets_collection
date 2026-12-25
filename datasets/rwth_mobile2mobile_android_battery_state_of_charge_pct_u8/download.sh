#!/usr/bin/env bash
# Download two period releases of the RWTH Mobile2Mobile Android battery field
# data (DOI 10.18154/RWTH-2025-00754) plus their MARC metadata records:
#   release 2026-04     record 1002905: the whole pinned 76 MB zip (33 devices)
#   release 2026-04-09  record 1044735 (DOI 10.18154/RWTH-2026-09770): a 7.18 GB
#                       zip64 of STORED members. Only its tail (central directory)
#                       and the pinned archive-order prefix of 204 of 972 members
#                       whose bytes end at or below offset 1,500,000,000
#                       (members_r2.tsv) are fetched, member by member, with HTTP
#                       range requests. The whole zip is never downloaded.
#
# Access note: publications.rwth-aachen.de answers cookie-less requests with a
# 164-byte JavaScript "fast-challenge" page whose only effect is to set the static
# cookie APP_INIT=1 and reload. Every browser visitor gets the same cookie; there
# is no login, token, account or captcha. We send that cookie with `-b APP_INIT=1`
# and reject anything that is not the exact pinned zip (size, PK magic, central-
# directory sha256, member table and every member CRC32).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="rwth_mobile2mobile_android_battery_state_of_charge_pct_u8"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE="https://publications.rwth-aachen.de/record/1002905"
ZIP_NAME="Dataset_from_Mobile_Battery_Data_Explorer_2026-04.zip"
ZIP_URL="$BASE/files/$ZIP_NAME"
ZIP_SIZE=76060541
MARC_URL="$BASE/export/xm"
COOKIE="APP_INIT=1"   # static cookie set by the site's own JS interstitial for every visitor

# Full-file sha256 (pinned from the first driver download, 2026-12-25; the
# central-directory hash + per-member CRC32 checks below already pin the content).
ZIP_SHA256="73b542c36e0628392427f4144227092a14d9616a9d26901e4e30262005af69e5"

# 1. MARC metadata record: license evidence (CC BY 4.0) for the exact record.
marc="$DL_DIR/record_1002905_marc.xml"
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -b "$COOKIE" -o "$marc.part" "$MARC_URL"
if ! grep -q 'LIC:(DE-HGF)CCBY4' "$marc.part" || ! grep -q '10.18154/RWTH-2025-00754' "$marc.part" \
   || ! grep -q "$ZIP_NAME" "$marc.part"; then
  echo "ERROR: MARC record lacks the CC BY 4.0 license code, the DOI or the pinned zip name" >&2
  head -c 400 "$marc.part" >&2 || true
  exit 1
fi
mv -f "$marc.part" "$marc"
echo "marc ok: $(wc -c < "$marc") bytes, CC BY 4.0 (LIC:(DE-HGF)CCBY4) present"

# 2. The release zip (resumable).
zip="$DL_DIR/$ZIP_NAME"
if [[ -f "$zip" && "$(stat -c %s "$zip")" == "$ZIP_SIZE" ]]; then
  echo "zip already present: $zip"
else
  part="$zip.part"
  if [[ -f "$part" ]]; then
    psize="$(stat -c %s "$part")"
    # a challenge page or oversized leftover cannot be resumed
    if (( psize > ZIP_SIZE )) || { (( psize >= 4 )) && [[ "$(head -c 4 "$part" | od -An -tx1 | tr -d ' \n')" != "504b0304" ]]; }; then
      echo "discarding invalid partial file ($psize bytes)"
      rm -f "$part"
    fi
  fi
  if [[ ! -f "$part" || "$(stat -c %s "$part")" != "$ZIP_SIZE" ]]; then
    curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      -b "$COOKIE" -o "$part" "$ZIP_URL"
  fi
  got="$(stat -c %s "$part")"
  if [[ "$got" != "$ZIP_SIZE" ]]; then
    echo "ERROR: zip is $got bytes, expected $ZIP_SIZE (challenge page or truncated transfer?)" >&2
    head -c 200 "$part" | od -c | head -5 >&2 || true
    exit 1
  fi
  mv -f "$part" "$zip"
fi

magic="$(head -c 4 "$zip" | od -An -tx1 | tr -d ' \n')"
if [[ "$magic" != "504b0304" ]]; then
  echo "ERROR: zip does not start with PK\\x03\\x04 (got $magic)" >&2
  exit 1
fi
sha="$(sha256sum "$zip" | cut -d' ' -f1)"
echo "zip sha256 $sha"
if [[ -n "$ZIP_SHA256" && "$sha" != "$ZIP_SHA256" ]]; then
  echo "ERROR: zip sha256 $sha != pinned $ZIP_SHA256" >&2
  exit 1
fi

# 3. Semantic check: size, central-directory sha256, exact 33-member table with
#    sizes and CRC32 (members.tsv), every member's CRC32 recomputed, PAR1 magic.
python3 -I -B "$RECIPE_DIR/scripts/rwth_soc.py" check-zip --zip "$zip" --members "$RECIPE_DIR/members.tsv"

# ---------------------------------------------------------------- release 2
R2_BASE="https://publications.rwth-aachen.de/record/1044735"
R2_ZIP_NAME="Dataset_from_Mobile_Battery_Data_Explorer_2026-04_2026-09.zip"
R2_URL="$R2_BASE/files/$R2_ZIP_NAME"
R2_ZIP_SIZE=7184974670
R2_CD_OFFSET=7184882832           # central directory start; tail = CD + zip64 EOCD + locator + EOCD
R2_DIR="$DL_DIR/r2026-04-09"
mkdir -p "$R2_DIR"

# 4. MARC record of the second release: CC BY 4.0, record DOI, zip name.
marc2="$DL_DIR/record_1044735_marc.xml"
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -b "$COOKIE" -o "$marc2.part" "$R2_BASE/export/xm"
if ! grep -q 'LIC:(DE-HGF)CCBY4' "$marc2.part" || ! grep -q '10.18154/RWTH-2026-09770' "$marc2.part" \
   || ! grep -q "$R2_ZIP_NAME" "$marc2.part"; then
  echo "ERROR: record 1044735 MARC lacks the CC BY 4.0 license code, the DOI or the zip name" >&2
  head -c 400 "$marc2.part" >&2 || true
  exit 1
fi
mv -f "$marc2.part" "$marc2"
echo "marc2 ok: $(wc -c < "$marc2") bytes, CC BY 4.0 (LIC:(DE-HGF)CCBY4) present"

# 5. Zip tail (91,838 bytes). Require HTTP 206 and the pinned total size in
#    Content-Range; r2-plan then checks its sha256, parses the zip64 central
#    directory, re-applies the selection rule and compares it with members_r2.tsv.
tail_f="$DL_DIR/r2_zip_tail.bin"
tail_len=$(( R2_ZIP_SIZE - R2_CD_OFFSET ))
if [[ ! -f "$tail_f" || "$(stat -c %s "$tail_f")" != "$tail_len" ]]; then
  code=$(curl -sS --retry 5 --retry-delay 5 --max-time 300 --max-filesize $(( tail_len + 4096 )) \
    -b "$COOKIE" -r "$R2_CD_OFFSET-" -D "$tail_f.hdr" -o "$tail_f.part" -w '%{http_code}' "$R2_URL" < /dev/null) || code="curl-error-$?"
  if [[ "$code" != "206" ]] || ! grep -qi "^content-range: bytes $R2_CD_OFFSET-$(( R2_ZIP_SIZE - 1 ))/$R2_ZIP_SIZE" "$tail_f.hdr"; then
    echo "ERROR: tail request returned HTTP $code / unexpected Content-Range (want total $R2_ZIP_SIZE)" >&2
    cat "$tail_f.hdr" >&2 || true
    exit 1
  fi
  mv -f "$tail_f.part" "$tail_f"
  rm -f "$tail_f.hdr"
fi
plan="$DL_DIR/r2_ranges.txt"
python3 -I -B "$RECIPE_DIR/scripts/rwth_soc.py" r2-plan --tail "$tail_f" --members-r2 "$RECIPE_DIR/members_r2.tsv" > "$plan"

# 6. Member segments (local header + data + data descriptor), one range request
#    each; resumable at member granularity (finished .seg / .parquet files are
#    kept across runs). --max-filesize stops a server that ignores Range from
#    sending the whole 7 GB file; the HTTP code must be 206.
n=0
while read -r name a b <&3; do
  n=$(( n + 1 ))
  stem="${name%.parquet}"
  [[ -f "$R2_DIR/$name" ]] && continue
  want=$(( b - a + 1 ))
  seg="$R2_DIR/$stem.seg"
  [[ -f "$seg" && "$(stat -c %s "$seg")" == "$want" ]] && continue
  ok=0
  for attempt in 1 2 3 4 5; do
    code=$(curl -sS --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 --max-filesize $(( want + 4096 )) \
      -b "$COOKIE" -r "$a-$b" -o "$seg.part" -w '%{http_code}' "$R2_URL" < /dev/null) || code="curl-error-$?"
    if [[ "$code" == "206" && "$(stat -c %s "$seg.part" 2>/dev/null)" == "$want" ]]; then
      mv -f "$seg.part" "$seg"; ok=1; break
    fi
    echo "member $name attempt $attempt failed (HTTP $code, $(stat -c %s "$seg.part" 2>/dev/null || echo 0) of $want bytes)"
    rm -f "$seg.part"
    sleep $(( attempt * 10 ))
  done
  if (( ! ok )); then
    echo "ERROR: could not fetch member $name; re-run download.sh to resume" >&2
    exit 1
  fi
  if (( n % 20 == 0 )); then echo "[$(date -Is)] fetched $n members"; fi
done 3< "$plan"
echo "release-2 segments present: $(wc -l < "$plan") members"

# 7. Validate every segment (local-header name/method, zip64 data descriptor,
#    CRC32 against the pinned table, PAR1 at head and tail) and store the member
#    bytes as <hash>.parquet; existing parquet files are re-checked.
python3 -I -B "$RECIPE_DIR/scripts/rwth_soc.py" r2-extract --dir "$R2_DIR" --members-r2 "$RECIPE_DIR/members_r2.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
