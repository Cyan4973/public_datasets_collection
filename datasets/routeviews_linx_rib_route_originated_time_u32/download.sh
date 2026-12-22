#!/usr/bin/env bash
# Download the pinned leading 6,000,000-byte prefix (HTTP Range bytes=0-5999999)
# of 24 monthly route-views.linx RIB dumps (00:00 UTC on the 1st, 2025-01..2026-12)
# plus the RouteViews license and commercial-terms pages.
# Resumable (a partial .part is completed with a follow-up range), stall-bounded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="routeviews_linx_rib_route_originated_time_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-routeviews-rib/1.0"
LICENSE_URL="https://www.routeviews.org/routeviews/"
TERMS_URL="https://www.routeviews.org/routeviews/licenses/"
EXPECTED_RIBS=24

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
if not re.search(r"licensed under a Creative Commons Attribution 4\.0 International License", text) or "CC BY 4.0" not in text:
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
    if r["id"].startswith("rib_"):
        lo, hi = (int(x) for x in r["byte_range"].split("-"))
        if lo != 0 or hi + 1 != int(r["size_bytes"]):
            raise SystemExit(f"FATAL: {r['id']}: byte_range {r['byte_range']} inconsistent with size_bytes {r['size_bytes']}")
        print(r["url"], r["size_bytes"], r["upstream_size_bytes"], r["local_path"].rsplit("/", 1)[1], r.get("sha256") or "-")
PY
)
[ "${#RESOURCES[@]}" -eq "$EXPECTED_RIBS" ] || { echo "FATAL: expected $EXPECTED_RIBS RIB resources, got ${#RESOURCES[@]}" >&2; exit 1; }

# Fetch bytes [start, size-1] of $url, appending to $part; validate status and Content-Range.
fetch_range() {
  local url="$1" part="$2" size="$3" upstream="$4" hdr="$5"
  local start=0
  [ -f "$part" ] && start="$(stat -c %s "$part")"
  local last=$((size - 1))
  [ "$start" -le "$last" ] || return 0
  local tmp="$part.chunk"
  rm -f "$tmp" "$hdr"
  if ! curl --fail --location --range "$start-$last" --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --silent --show-error \
      --user-agent "$UA" --dump-header "$hdr" --output "$tmp" "$url"; then
    # keep whatever arrived (valid prefix of the requested range) for the next attempt
    if [ -s "$tmp" ] && python3 -I - "$hdr" "$start" "$last" "$upstream" <<'PY'
import re, sys
hdr, start, last, upstream = sys.argv[1], *map(int, sys.argv[2:])
blocks = re.split(r"\r?\n\r?\n", open(hdr, encoding="latin-1").read().strip())
b = blocks[-1]
m = re.search(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", b)
ok = b.startswith("HTTP/") and " 206" in b.split("\n", 1)[0] and m and (int(m[1]), int(m[2]), int(m[3])) == (start, last, upstream)
sys.exit(0 if ok else 1)
PY
    then
      cat "$tmp" >> "$part"
    fi
    rm -f "$tmp"
    return 1
  fi
  # explicit exit: errexit is suspended inside the caller's `until` condition
  python3 -I - "$hdr" "$start" "$last" "$upstream" <<'PY' || { rm -f "$tmp"; exit 1; }
import re, sys
hdr, start, last, upstream = sys.argv[1], *map(int, sys.argv[2:])
blocks = re.split(r"\r?\n\r?\n", open(hdr, encoding="latin-1").read().strip())
b = blocks[-1]
status = b.split("\n", 1)[0].strip()
if not (status.startswith("HTTP/") and status.split()[1] == "206"):
    raise SystemExit(f"FATAL: expected HTTP 206 Partial Content, got {status!r}")
m = re.search(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", b)
if not m:
    raise SystemExit("FATAL: response lacks a Content-Range header")
got = (int(m[1]), int(m[2]), int(m[3]))
if got != (start, last, upstream):
    raise SystemExit(f"FATAL: Content-Range {got} != expected {(start, last, upstream)} (upstream file changed?)")
PY
  local got
  got="$(stat -c %s "$tmp")" || exit 1
  if [ "$got" != "$((last - start + 1))" ]; then
    echo "FATAL: received $got bytes for range $start-$last" >&2; rm -f "$tmp"; exit 1
  fi
  cat "$tmp" >> "$part"
  rm -f "$tmp"
}

SUMS="$DOWNLOAD_DIR/SHA256SUMS"
: > "$SUMS.part"
total=0
for line in "${RESOURCES[@]}"; do
  read -r url size upstream name pinned <<<"$line"
  out="$DOWNLOAD_DIR/$name"
  hdr="$DOWNLOAD_DIR/$name.headers"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "cache_hit $name bytes=$size"
  else
    rm -f "$out"
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      echo "discarding oversized partial $out.part"; rm -f "$out.part"
    fi
    echo "downloading $url range=0-$((size - 1)) upstream_bytes=$upstream"
    attempt=0
    until fetch_range "$url" "$out.part" "$size" "$upstream" "$hdr"; do
      attempt=$((attempt + 1))
      [ "$attempt" -lt 5 ] || { echo "FATAL: download failed after retries: $url" >&2; exit 1; }
      echo "retrying (resume from $(stat -c %s "$out.part" 2>/dev/null || echo 0)) $name attempt=$attempt"; sleep 10
    done
    actual="$(stat -c %s "$out.part")"
    if [ "$actual" != "$size" ]; then
      echo "FATAL: $name size $actual != pinned prefix $size" >&2; exit 1
    fi
    mv "$out.part" "$out"
  fi
  # semantic validation: size, bzip2 magic, first MRT record = TD2 PEER_INDEX_TABLE stamped within 10 min after 00:00 UTC of the file date
  python3 -I "$RECIPE_DIR/scripts/linx_mrt.py" check "$out"
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$pinned" != "-" ] && [ "$pinned" != "$sha" ]; then
    echo "FATAL: $name sha256 $sha != pinned $pinned" >&2; exit 1
  fi
  printf '%s  %s\n' "$sha" "$name" >> "$SUMS.part"
  echo "ok $name bytes=$size sha256=$sha"
  total=$((total + size))
done
mv "$SUMS.part" "$SUMS"
echo "rib_prefixes=${#RESOURCES[@]} total_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
