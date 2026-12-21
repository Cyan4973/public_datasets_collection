#!/usr/bin/env bash
# Fetch the pinned FCC PRS clock-auction bid tables (one file per auction).
# Every URL, container type (zip or csv), size and sha256 comes from auctions.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fcc_prs_spectrum_auction_bid_price_usd_u32"
TABLE="$RECIPE_DIR/auctions.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-fcc-prs/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

check_file() {
  local path="$1" size="$2" sha="$3"
  [ -s "$path" ] || return 1
  [ "$(wc -c < "$path" | tr -d ' ')" = "$size" ] || return 1
  printf '%s  %s\n' "$sha" "$path" | sha256sum --check --status || return 1
}

fetch() {
  # The PRS server streams the files without Content-Length and ignores Range.
  # A leftover .part is resumed with -C -; if the server refuses to resume
  # (curl exit 33) or the transfer stalls, the .part is discarded and refetched.
  local url="$1" out="$2" attempt rc
  for attempt in 1 2 3 4; do
    rc=0
    curl --fail --location --silent --show-error --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$url" || rc=$?
    if [ "$rc" = "0" ]; then
      mv "$out.part" "$out"
      return 0
    fi
    echo "warn: curl rc=$rc attempt=$attempt url=$url; restarting from zero"
    rm -f "$out.part"
    sleep 5
  done
  echo "FATAL: could not fetch $url" >&2
  return 1
}

# Semantic payload check, run on every file (cached or fresh).
#   zip: PK magic and exactly the expected CSV member.
#   csv: a plain-text report (no zip magic, no HTML/JSON body).
#   both: the pinned header (UTF-8 BOM stripped), the auction id at the start
#   of the first data row, and exactly the pinned number of data rows, so a
#   truncated or capped report response is fatal.
CHECK_PY="$(cat <<'EOF'
import csv, io, sys, zipfile
path, container, member, header, auction, rows = sys.argv[1:7]
with open(path, "rb") as fh:
    magic = fh.read(4)
if container == "zip":
    if magic != b"PK\x03\x04":
        raise SystemExit(f"FATAL: {path} is not a zip (no PK magic)")
    zf = zipfile.ZipFile(path)
    if zf.namelist() != [member]:
        raise SystemExit(f"FATAL: {path} members {zf.namelist()} != [{member}]")
    raw = zf.open(member)
elif container == "csv":
    body = magic[3:] if magic.startswith(b"\xef\xbb\xbf") else magic
    if magic.startswith(b"PK") or body[:1] in (b"<", b"{", b"["):
        raise SystemExit(f"FATAL: {path} does not look like a plain CSV: {magic!r}")
    raw = open(path, "rb")
else:
    raise SystemExit(f"FATAL: unknown container {container!r}")
with raw:
    text = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
    first = text.readline().rstrip("\r\n")
    second = text.readline()
    if first != header:
        raise SystemExit(f"FATAL: {path} header mismatch: {first!r}")
    if not second.startswith(f"{auction},"):
        raise SystemExit(f"FATAL: {path} first data row is not auction {auction}: {second[:80]!r}")
    n = 1 + sum(1 for _ in csv.reader(text))
if n != int(rows):
    raise SystemExit(f"FATAL: {path} has {n} data rows, pinned {rows}")
print(f"payload_ok auction={auction} container={container} member={member} data_rows={n}")
EOF
)"

tail -n +2 "$TABLE" | while IFS=$'\t' read -r auction resource container url member size sha col rows band header; do
  case "$container" in zip|csv) ;; *) echo "FATAL: auction $auction: unknown container $container" >&2; exit 1 ;; esac
  case "$url" in https://auctiondata.fcc.gov/public/projects/*) ;; *) echo "FATAL: auction $auction: unexpected url $url" >&2; exit 1 ;; esac
  out="$DOWNLOAD_DIR/auction${auction}_${resource}.${container}"
  if check_file "$out" "$size" "$sha" && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit auction=$auction path=$out"
  else
    rm -f "$out"
    echo "fetch auction=$auction url=$url expected_bytes=$size"
    fetch "$url" "$out"
    if ! check_file "$out" "$size" "$sha"; then
      echo "FATAL: auction $auction: size/sha256 mismatch (expected $size bytes, sha256 $sha); got $(wc -c < "$out") bytes $(sha256sum "$out" | cut -d' ' -f1)" >&2
      mv "$out" "$out.rejected"
      exit 1
    fi
  fi
  python3 -I -c "$CHECK_PY" "$out" "$container" "$member" "$header" "$auction" "$rows"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
