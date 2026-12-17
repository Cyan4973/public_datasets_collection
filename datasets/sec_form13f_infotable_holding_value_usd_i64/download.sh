#!/usr/bin/env bash
# Download the 16 pinned dollar-era SEC Form 13F data set zips (2023q1 ..
# 01sep2026-30nov2026; VALUE in whole dollars since 2023-01-03), plus the
# 13F listing page and the sec.gov policy page carrying the redistribution
# statement. Every zip is size-pinned, its INFOTABLE.tsv member CRC-32 and
# uncompressed size are pinned and re-inflated, its own metadata/readme must
# state VALUE is "rounded to the nearest dollar", and every filing in its
# SUBMISSION.tsv must be dated on/after 2023-01-03.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sec_form13f_infotable_holding_value_usd_i64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
MARK_DIR="$DOWNLOAD_DIR/.validated"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/resources.tsv"
PARSER="$RECIPE_DIR/scripts/form13f_value.py"
LISTING_URL="https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets"
POLICY_URL="https://www.sec.gov/privacy"
# SEC fair-access policy: declare who you are; override with your own contact.
UA="${SEC_USER_AGENT:-openzl-public-datasets-collection/1.0 (research dataset recipe; contact: openzl-datasets@example.org)}"

mkdir -p "$DOWNLOAD_DIR" "$META_DIR" "$MARK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

fetch_small() {
  local url="$1" out="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
  sleep 0.5
}

# 1. Listing page (unpinned; cross-check that pinned URLs are still listed).
fetch_small "$LISTING_URL" "$META_DIR/form-13f-data-sets.html"
# 2. Redistribution statement (fatal if missing).
fetch_small "$POLICY_URL" "$META_DIR/sec_privacy.html"

python3 -I - "$META_DIR/sec_privacy.html" "$META_DIR/form-13f-data-sets.html" "$RESOURCES" <<'PY'
import html, re, sys
def text(p):
    t = open(p, encoding="utf-8", errors="replace").read()
    t = re.sub(r"<script.*?</script>", " ", t, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t).replace("’", "'")
policy = text(sys.argv[1])
needle = "Information presented on sec.gov is considered public information and may be copied or further distributed by users of the web site without the SEC's permission"
if needle not in policy:
    sys.exit("FATAL: sec.gov policy page no longer carries the expected redistribution statement")
print("license_statement_ok=1")
raw = open(sys.argv[2], encoding="utf-8", errors="replace").read()
listed = set(re.findall(r'href="(/files/[^"]*form-13f-data-sets/[^"]*_form13f\.zip)"', raw))
pinned = set()
for line in open(sys.argv[3]).read().splitlines()[1:]:
    pinned.add(line.split("\t")[3].replace("https://www.sec.gov", ""))
missing = sorted(pinned - listed)
print(f"listing_links={len(listed)} pinned={len(pinned)} pinned_not_listed={len(missing)}")
for m in missing:
    print(f"WARNING: pinned URL not on listing page (still fetched): {m}")
for e in sorted(listed - pinned):
    if not re.search(r"/20(1\d|2[0-2])q\d_form13f\.zip$", e):
        print(f"INFO: newer/unpinned dollar-era listing link ignored: {e}")
PY

total=0
count=0
while IFS=$'\t' read -r label ws we url size lastmod member crc usize; do
  [ "$label" = "label" ] && continue
  name="${url##*/}"
  out="$DOWNLOAD_DIR/$name"
  mark="$MARK_DIR/$name.ok"
  if [ -f "$out" ] && [ -f "$mark" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ] \
     && [ "$(cat "$mark")" = "$size:$crc" ]; then
    echo "cache_hit $name bytes=$size"
  else
    rm -f "$mark"
    if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" != "$size" ]; then
      echo "discarding $name: size $(wc -c < "$out" | tr -d ' ') != pinned $size"
      rm -f "$out"
    fi
    if [ ! -f "$out" ]; then
      part="$out.part"
      if [ -f "$part" ] && [ "$(wc -c < "$part" | tr -d ' ')" -gt "$size" ]; then
        echo "discarding oversized partial $part"; rm -f "$part"
      fi
      if [ ! -f "$part" ] || [ "$(wc -c < "$part" | tr -d ' ')" -lt "$size" ]; then
        echo "downloading $label $url expected_bytes=$size"
        curl --fail --location --silent --show-error --continue-at - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 \
          --user-agent "$UA" --output "$part" "$url" < /dev/null
        sleep 1
      fi
      got="$(wc -c < "$part" | tr -d ' ')"
      if [ "$got" != "$size" ]; then
        echo "FATAL: $name size $got != pinned $size (upstream changed? re-pin resources.tsv)" >&2
        exit 1
      fi
      mv "$part" "$out"
    fi
    python3 -I "$PARSER" validate-zip --resources "$RESOURCES" --zip "$out" < /dev/null
    printf '%s' "$size:$crc" > "$mark"
  fi
  total=$((total + size))
  count=$((count + 1))
done < "$RESOURCES"

if [ "$count" != 16 ]; then
  echo "FATAL: expected 16 dollar-era zips, processed $count" >&2
  exit 1
fi
(cd "$DOWNLOAD_DIR" && sha256sum ./*_form13f.zip > SHA256SUMS)
echo "zips=$count total_zip_bytes=$total sha256sums=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
