#!/usr/bin/env bash
# Download the 162 pinned route-views.eqix MRT UPDATES files (00:00 UTC slot
# on the 1st and 15th of every month, 2020-01 .. 2026-12; 6 slots that are
# absent (404) or empty (14-byte bzip2) upstream are skipped, see manifest
# [schedule]) plus the RouteViews license and commercial-terms pages.
# Resumable (curl -C -), stall-bounded (no --max-time on data files),
# ETag/size-pinned, bzip2-integrity-checked and fully decoded (MRT framing,
# BGP lengths, NLRI prefix bounds, no LOCAL/ADD-PATH subtypes) before acceptance.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="routeviews_eqix_bgp4mp_update_announced_ipv4_prefix_addr_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-routeviews-updates/1.0"
LICENSE_URL="https://www.routeviews.org/routeviews/"
TERMS_URL="https://www.routeviews.org/routeviews/licenses/"
EXPECTED_FILES=162

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# --- license evidence -------------------------------------------------------
lic="$DOWNLOAD_DIR/routeviews_license_page.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$lic.part" "$LICENSE_URL"
mv "$lic.part" "$lic"
python3 -I - "$lic" <<'PY'
import html, re, sys
raw = open(sys.argv[1], encoding="utf-8", errors="replace").read()
raw = re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", " ", raw)
text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw)))
if not re.search(r"RouteViews Data.{0,5} is licensed under a Creative Commons Attribution 4\.0 International License", text) or "CC BY 4.0" not in text:
    raise SystemExit("FATAL: RouteViews CC BY 4.0 data-license statement not found on license page")
print("license_ok=CC-BY-4.0")
PY

terms="$DOWNLOAD_DIR/routeviews_commercial_terms_page.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$terms.part" "$TERMS_URL"
mv "$terms.part" "$terms"
python3 -I - "$terms" <<'PY'
import html, re, sys
raw = open(sys.argv[1], encoding="utf-8", errors="replace").read()
raw = re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", " ", raw)
text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw)))
checks = {
    "title": r"Commercial Terms of Use for RouteViews BGP Data Services",
    "grant": r"licensed under a Creative Commons Attribution 4\.0 International License",
    "attribution": r"utilizes data provided by RouteViews \( ?www\.routeviews\.org ?\)\. Use of this data is subject to the CC BY 4\.0 license",
}
missing = [k for k, rx in checks.items() if not re.search(rx, text)]
if missing:
    raise SystemExit(f"FATAL: RouteViews commercial-terms page lacks expected text: {missing}")
print("commercial_terms_ok=CC-BY-4.0+attribution_line")
PY

# --- resource list from the manifest ------------------------------------------
mapfile -t RESOURCES < <(python3 -I - "$RECIPE_DIR/manifest.toml" <<'PY'
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
for r in m["resources"]:
    if r["id"].startswith("updates_"):
        assert r["url"].startswith("https://archive.routeviews.org/route-views.eqix/bgpdata/"), r["url"]
        assert r["url"].endswith(("01.0000.bz2", "15.0000.bz2")), r["url"]
        print(r["url"], r["size_bytes"], r["local_path"].rsplit("/", 1)[1], r["etag"], r.get("sha256") or "-")
PY
)
[ "${#RESOURCES[@]}" -eq "$EXPECTED_FILES" ] || { echo "FATAL: expected $EXPECTED_FILES UPDATES resources, got ${#RESOURCES[@]}" >&2; exit 1; }

head_etag() {  # print the ETag (quotes and W/ stripped) and Content-Length of a URL
  curl --fail --silent --show-error --location --head --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 60 --user-agent "$UA" "$1" \
    | tr -d '\r' | awk 'tolower($1)=="etag:" {e=$2} tolower($1)=="content-length:" {l=$2} END {gsub(/^W\//,"",e); gsub(/"/,"",e); print e, l}'
}

SUMS="$DOWNLOAD_DIR/SHA256SUMS"
: > "$SUMS.part"
total=0
for line in "${RESOURCES[@]}"; do
  read -r url size name etag pinned <<<"$line"
  out="$DOWNLOAD_DIR/$name"
  read -r live_etag live_len < <(head_etag "$url")
  if [ "$live_etag" != "$etag" ] || [ "$live_len" != "$size" ]; then
    echo "FATAL: $name upstream changed: etag $live_etag (pinned $etag) length $live_len (pinned $size)" >&2; exit 1
  fi
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "cache_hit $name bytes=$size"
  else
    rm -f "$out"
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      echo "discarding oversized partial $out.part"; rm -f "$out.part"
    fi
    echo "downloading $url expected_bytes=$size"
    attempt=0
    until { [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" = "$size" ]; } || curl --fail --location --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --silent --show-error \
        --user-agent "$UA" --output "$out.part" "$url"; do
      attempt=$((attempt + 1))
      [ "$attempt" -lt 5 ] || { echo "FATAL: download failed after retries: $url" >&2; exit 1; }
      echo "retrying (resume) $name attempt=$attempt"; sleep 10
    done
    actual="$(stat -c %s "$out.part")"
    if [ "$actual" != "$size" ]; then
      echo "FATAL: $name size $actual != pinned $size" >&2; rm -f "$out.part"; exit 1
    fi
    mv "$out.part" "$out"
  fi
  # semantic validation: bzip2 integrity, then a full MRT/BGP/NLRI decode
  bzip2 -t "$out" || { echo "FATAL: bzip2 integrity test failed for $name" >&2; exit 1; }
  python3 -I "$RECIPE_DIR/scripts/rv_nlri.py" check "$out"
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$pinned" != "-" ] && [ "$pinned" != "$sha" ]; then
    echo "FATAL: $name sha256 $sha != pinned $pinned" >&2; exit 1
  fi
  printf '%s  %s\n' "$sha" "$name" >> "$SUMS.part"
  echo "ok $name bytes=$size sha256=$sha"
  total=$((total + size))
done
mv "$SUMS.part" "$SUMS"
echo "updates_files=${#RESOURCES[@]} total_bytes=$total skipped_slots=20220301,20241201,20241215,20250101,20250115 (empty upstream),20260201 (404)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
