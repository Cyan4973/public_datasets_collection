#!/usr/bin/env bash
# Fetch the pinned monthly Tor CollecTor relay extra-info archives (17 months,
# every 4th month 2021-06 .. 2026-10; 4,443,480,024 bytes total) plus the Tor
# Metrics license page. Archives are pinned by exact size and by the sha256
# published in https://collector.torproject.org/index/index.json.xz.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tor_collector_relay_extrainfo_byte_history_u64"
BASE_URL="https://collector.torproject.org/archive/relay-descriptors/extra-infos"
LICENSE_URL="https://metrics.torproject.org/about.html"
MONTHS_TSV="$RECIPE_DIR/scripts/months.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-tor-extrainfo/1.0"

mkdir -p "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# --- license evidence (small page; wording checked, not byte-pinned) ---------
lic="$DOWNLOAD_DIR/license/metrics_about.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
  --max-time 120 --max-filesize 2000000 --user-agent "$UA" --output "$lic.part" "$LICENSE_URL"
mv "$lic.part" "$lic"
python3 -I - "$lic" <<'PY'
import html, re, sys
t = open(sys.argv[1], encoding="utf-8", errors="replace").read()
t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))
need = ["freely available under a CC0 no copyright declaration",
        "the Tor Project has waived all copyright and related or neighboring rights in the data"]
missing = [n for n in need if n not in t]
if missing:
    raise SystemExit(f"license page no longer contains the expected CC0 wording: {missing}")
print("license_check=ok CC0-1.0 (Tor Metrics data)")
PY

# --- archives -----------------------------------------------------------------
check_payload() {  # semantic check: xz -> ustar member of the right month holding an extra-info descriptor
  python3 -I - "$1" "$2" <<'PY'
import lzma, sys
path, ym = sys.argv[1], sys.argv[2]
dec = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
with open(path, "rb") as fh:
    out = dec.decompress(fh.read(1 << 20), 1 << 20)
hdr = out[:512]
name = hdr[:100].split(b"\0", 1)[0].decode("ascii", "replace")
if hdr[257:262] != b"ustar" or not name.startswith(f"extra-infos-{ym}/"):
    raise SystemExit(f"{path}: not a ustar archive of extra-infos-{ym} (first member {name!r})")
body = out[512:8192]
if b"@type extra-info 1.0" not in body or b"\nextra-info " not in body or b"\npublished " not in body:
    raise SystemExit(f"{path}: first member is not a relay extra-info descriptor")
print(f"payload_check=ok first_member={name}")
PY
}

total=0
nmonths=0
while IFS=$'\t' read -r ym size sha; do
  case "$ym" in ''|'#'*) continue ;; esac
  name="extra-infos-$ym.tar.xz"
  out="$DOWNLOAD_DIR/$name"
  url="$BASE_URL/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $name"
  else
    rm -f "$out"
    if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$out.part"; fi
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      echo "partial larger than pinned size; restarting $name"
      rm -f "$out.part"
    fi
    echo "[$(date -Is)] fetching $url expected_bytes=$size"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$url"
    got="$(stat -c %s "$out.part")"
    if [ "$got" != "$size" ]; then
      echo "FATAL: $name size $got != pinned $size (upstream changed or transfer broken)" >&2
      exit 1
    fi
    mv "$out.part" "$out"
  fi
  if ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "FATAL: $name sha256 mismatch against pinned CollecTor index value; removing" >&2
    rm -f "$out"
    exit 1
  fi
  check_payload "$out" "$ym"
  total=$((total + size))
  nmonths=$((nmonths + 1))
  echo "ok $name bytes=$size sha256=$sha"
done < "$MONTHS_TSV"

if [ "$nmonths" != "17" ] || [ "$total" != "4443480024" ]; then
  echo "FATAL: expected 17 archives / 4443480024 bytes, got $nmonths / $total" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID archives=$nmonths bytes=$total"
