#!/usr/bin/env bash
# Download the 418 pinned SEC fails-to-deliver half-month zips (cnsfails200907a
# .. cnsfails202611b), plus the listing page (cross-check of the pinned URLs)
# and the sec.gov policy page carrying the redistribution statement.
# Each zip is size-pinned (resources.tsv), SHA-256-pinned when a hash is
# recorded, CRC-checked, and structurally validated by scripts/ftd.py
# (single member, name informational, exact header, 5-pipe rows, trailer record
# count / total quantity consistency, settlement dates inside the file's month).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sec_cns_fails_to_deliver_balance_shares_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
MARK_DIR="$DOWNLOAD_DIR/.validated"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/resources.tsv"
PARSER="$RECIPE_DIR/scripts/ftd.py"
LISTING_URL="https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data"
POLICY_URL="https://www.sec.gov/privacy"
EXPECTED_FILES=418
# SEC requires automated clients to declare a User-Agent; override with your own contact.
UA="${SEC_USER_AGENT:-openzl-public-datasets-collection/1.0 (research dataset recipe; contact: openzl-datasets@example.org)}"

mkdir -p "$DOWNLOAD_DIR" "$META_DIR" "$MARK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

fetch_small() {
  local url="$1" out="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$out.part" "$url" < /dev/null
  mv "$out.part" "$out"
  sleep 0.3
}

# 1. Listing page (informational cross-check of the pinned URLs).
fetch_small "$LISTING_URL" "$META_DIR/fails-deliver-data.html"
# 2. Redistribution statement (fatal if missing).
fetch_small "$POLICY_URL" "$META_DIR/sec_privacy.html"

python3 -I - "$META_DIR/sec_privacy.html" "$META_DIR/fails-deliver-data.html" "$RESOURCES" <<'PY'
import html, re, sys
def text(p):
    t = open(p, encoding="utf-8", errors="replace").read()
    t = re.sub(r"<script.*?</script>", " ", t, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t).replace("’", "'")
policy = text(sys.argv[1])
needle = ("Information presented on sec.gov is considered public information and may be copied "
          "or further distributed by users of the web site without the SEC's permission")
if needle not in policy:
    sys.exit("FATAL: sec.gov policy page no longer carries the expected redistribution statement")
print("license_statement_ok=1")
page = text(sys.argv[2])
for kw in ("aggregate net balance of shares that failed to be delivered",
           "Continuous Net Settlement"):
    if kw not in page:
        print(f"WARNING: listing page no longer contains {kw!r}")
raw = open(sys.argv[2], encoding="utf-8", errors="replace").read()
listed = set(re.findall(r'href="(?:https://www\.sec\.gov)?(/files/[^"]*cnsfails[^"]*\.zip)"', raw))
pinned = set()
for line in open(sys.argv[3], encoding="utf-8").read().splitlines()[1:]:
    if line.strip():
        pinned.add(line.split("\t")[1].replace("https://www.sec.gov", ""))
missing = sorted(pinned - listed)
extra = sorted(listed - pinned)
print(f"listing_links={len(listed)} pinned={len(pinned)} pinned_not_listed={len(missing)} listed_not_pinned={len(extra)}")
for m in missing:
    print(f"WARNING: pinned URL not on listing page (still fetched): {m}")
for e in extra:
    print(f"INFO: unpinned listing link ignored (newer period or alternate copy): {e}")
PY

# Content-policy deviations (not transport/structure failures) are collected
# here instead of aborting the run; build.sh enforces the policy strictly.
WARN_FILE="$DOWNLOAD_DIR/content_warnings.tsv"
touch "$WARN_FILE"   # kept across resumed runs (cache hits are not re-parsed)
total=0
count=0
while IFS=$'\t' read -r period url size member lastmod sha; do
  [ "$period" = "period" ] && continue
  [ -z "$period" ] && continue
  name="${url##*/}"
  out="$DOWNLOAD_DIR/$name"
  mark="$MARK_DIR/$name.ok"
  if [ -f "$out" ] && [ -f "$mark" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ] \
     && [ "$(cat "$mark")" = "$size" ]; then
    echo "cache_hit $period $name bytes=$size"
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
        echo "downloading $period $url expected_bytes=$size"
        curl --fail --location --silent --show-error --continue-at - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 \
          --user-agent "$UA" --output "$part" "$url" < /dev/null
        sleep 0.3   # stay well under SEC's 10 requests/s fair-access limit
      fi
      got="$(wc -c < "$part" | tr -d ' ')"
      if [ "$got" != "$size" ]; then
        echo "FATAL: $name size $got != pinned $size (upstream changed? re-pin resources.tsv)" >&2
        exit 1
      fi
      mv "$part" "$out"
    fi
    python3 -I "$PARSER" validate-zip --resources "$RESOURCES" --zip "$out" \
      --warnings-file "$WARN_FILE" < /dev/null
    printf '%s' "$size" > "$mark"
  fi
  if [ -n "$sha" ] && [ "$sha" != "-" ]; then
    printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status || {
      echo "FATAL: SHA-256 mismatch for $name" >&2; exit 1; }
  fi
  total=$((total + size))
  count=$((count + 1))
done < "$RESOURCES"

if [ "$count" != "$EXPECTED_FILES" ]; then
  echo "FATAL: expected $EXPECTED_FILES half-month zips, processed $count" >&2
  exit 1
fi
(cd "$DOWNLOAD_DIR" && sha256sum cnsfails*.zip > SHA256SUMS)
nwarn=$(wc -l < "$WARN_FILE" | tr -d ' ')
echo "content_warnings=$nwarn (see $WARN_FILE)"
echo "zips=$count total_zip_bytes=$total sha256sums=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
