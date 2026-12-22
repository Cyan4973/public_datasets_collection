#!/usr/bin/env bash
# Fetch the pinned July monthly Tor CollecTor relay server-descriptor archives
# (21 archives, 2006-07 .. 2026-07; 4,451,310,960 bytes total) plus the Tor
# Metrics license page. Archives are pinned by exact size and by the sha256
# published in https://collector.torproject.org/index/index.json.xz
# (scripts/months.tsv, base64 converted to hex).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tor_collector_relay_server_descriptor_advertised_bandwidth_rate_u32"
BASE_URL="https://collector.torproject.org/archive/relay-descriptors/server-descriptors"
LICENSE_URL="https://metrics.torproject.org/about.html"
MONTHS_TSV="$RECIPE_DIR/scripts/months.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-tor-serverdesc/1.0"
EXPECTED_ARCHIVES=21
EXPECTED_BYTES=4451310960

mkdir -p "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# --- license evidence (small page; wording checked on tag-stripped text) ------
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
check_payload() {  # semantic check: xz -> ustar; first regular member is a relay server descriptor of that month
  python3 -I - "$1" "$2" <<'PY'
import lzma, sys
path, ym = sys.argv[1], sys.argv[2]
dec = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
with open(path, "rb") as fh:
    out = dec.decompress(fh.read(1 << 20), 4 << 20)
pos = 0
while pos + 512 <= len(out):
    hdr = out[pos:pos + 512]
    if hdr == b"\0" * 512:
        break
    if hdr[257:262] != b"ustar":
        raise SystemExit(f"{path}: not a ustar tar archive")
    name = hdr[:100].split(b"\0", 1)[0].decode("ascii", "replace")
    if not name.startswith(f"server-descriptors-{ym}/"):
        raise SystemExit(f"{path}: member {name!r} is outside server-descriptors-{ym}/")
    size = int(hdr[124:136].split(b"\0", 1)[0].strip() or b"0", 8)
    typ = hdr[156:157]
    body = out[pos + 512:pos + 512 + size]
    if typ in (b"0", b"\0"):
        if not body.startswith(b"@type server-descriptor 1.") or b"\nrouter " not in body \
                or b"\nbandwidth " not in body:
            raise SystemExit(f"{path}: first member {name!r} is not a relay server descriptor")
        print(f"payload_check=ok first_member={name}")
        break
    pos += 512 + (size + 511) // 512 * 512
else:
    raise SystemExit(f"{path}: no regular member found in the first decompressed block")
PY
}

total=0
narch=0
while IFS=$'\t' read -r ym size sha; do
  case "$ym" in ''|'#'*) continue ;; esac
  name="server-descriptors-$ym.tar.xz"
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
  narch=$((narch + 1))
  echo "ok $name bytes=$size sha256=$sha"
done < "$MONTHS_TSV"

if [ "$narch" != "$EXPECTED_ARCHIVES" ] || [ "$total" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: expected $EXPECTED_ARCHIVES archives / $EXPECTED_BYTES bytes, got $narch / $total" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID archives=$narch bytes=$total"
