#!/usr/bin/env bash
# Download the 14 pinned IRS SOI annual Form 990 extract zips (returns filed in
# calendar years 2012 .. 2025; the 990-EZ and 990-PF extracts are NOT fetched),
# plus the SOI landing page (cross-check that the pinned URLs are still listed)
# and the IRS.gov "Use of content" page carrying the copyright notice.
# Every zip is size-pinned; its single member name, central-directory CRC-32
# and sizes are pinned (resources.tsv), the member is fully re-inflated
# (zipfile verifies the CRC-32) and its header must carry the needed columns.
# A non-empty sha256 pin in resources.tsv is enforced; SHA256SUMS is written.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="irs_soi_eo_extract990_total_revenue_assets_usd_i64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
MARK_DIR="$DOWNLOAD_DIR/.validated"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/resources.tsv"
PARSER="$RECIPE_DIR/scripts/eo990.py"
LANDING_URL="https://www.irs.gov/statistics/soi-tax-stats-annual-extract-of-tax-exempt-organization-financial-data"
POLICY_URL="https://www.irs.gov/about-irs/use-of-content-from-irsgov"
EXPECTED_ZIPS=14

mkdir -p "$DOWNLOAD_DIR" "$META_DIR" "$MARK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

fetch_small() {
  local url="$1" out="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --output "$out.part" "$url"
  mv "$out.part" "$out"
}

fetch_small "$LANDING_URL" "$META_DIR/soi_eo_extract_landing.html"
fetch_small "$POLICY_URL" "$META_DIR/irs_use_of_content.html"

python3 -I - "$META_DIR/irs_use_of_content.html" "$META_DIR/soi_eo_extract_landing.html" "$RESOURCES" <<'PY'
import html, re, sys
def text(p):
    t = open(p, encoding="utf-8", errors="replace").read()
    t = re.sub(r"<script.*?</script>", " ", t, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t).replace("\u2019", "'")
policy = text(sys.argv[1])
needle = ("Content on this website that was created or maintained by federal employees in the course "
          "of their duties is not subject to copyright and may be freely copied")
if needle not in policy:
    sys.exit("FATAL: IRS.gov 'Use of content' page no longer carries the expected copyright notice")
print("copyright_notice_ok=1")
landing = text(sys.argv[2])
if "Form 990 extract" not in landing or "selected financial data" not in landing:
    sys.exit("FATAL: SOI landing page does not look like the EO financial extract page")
raw = open(sys.argv[2], encoding="utf-8", errors="replace").read()
listed = set(re.findall(r'href="(/pub/irs-soi/[0-9]{2}eo(?:fin)?extract990\.zip)"', raw, flags=re.I))
pinned = set()
for line in open(sys.argv[3]).read().splitlines()[1:]:
    if line.strip():
        pinned.add(line.split("\t")[1].replace("https://www.irs.gov", ""))
print(f"listing_links={len(listed)} pinned={len(pinned)}")
for m in sorted(pinned - listed):
    print(f"WARNING: pinned URL not on landing page (still fetched): {m}")
for e in sorted(listed - pinned):
    print(f"INFO: unpinned Form 990 extract on landing page ignored: {e}")
PY

total=0
count=0
while IFS=$'\t' read -r year url size lastmod member layout crc usize csize sha; do
  [ "$year" = "year" ] && continue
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
        echo "downloading $year $url expected_bytes=$size (pinned Last-Modified: $lastmod)"
        curl --fail --location --silent --show-error --continue-at - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 \
          --output "$part" "$url" < /dev/null
      fi
      got="$(wc -c < "$part" | tr -d ' ')"
      if [ "$got" != "$size" ]; then
        echo "FATAL: $name size $got != pinned $size (IRS re-published a corrected extract? re-pin with discover.sh)" >&2
        exit 1
      fi
      mv "$part" "$out"
    fi
    if [ -n "${sha:-}" ] && [ "$sha" != "-" ]; then
      got_sha="$(sha256sum "$out" | cut -d' ' -f1)"
      if [ "$got_sha" != "$sha" ]; then
        echo "FATAL: $name sha256 $got_sha != pinned $sha (upstream drift; re-pin deliberately)" >&2
        exit 1
      fi
    fi
    python3 -I "$PARSER" validate-zip --resources "$RESOURCES" --zip "$out" < /dev/null
    printf '%s' "$size:$crc" > "$mark"
  fi
  total=$((total + size))
  count=$((count + 1))
done < "$RESOURCES"

if [ "$count" != "$EXPECTED_ZIPS" ]; then
  echo "FATAL: expected $EXPECTED_ZIPS annual zips, processed $count" >&2
  exit 1
fi
(cd "$DOWNLOAD_DIR" && sha256sum ./*.zip > SHA256SUMS)
cat "$DOWNLOAD_DIR/SHA256SUMS"
echo "zips=$count total_zip_bytes=$total sha256sums=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
