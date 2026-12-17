#!/usr/bin/env bash
# Download the 140 pinned EPA RadNet per-station multi-year CSV zips listed in
# sources.tsv. Resumable (curl -C -), stall-bounded, size-pinned, and each zip
# is semantically validated (CRC, CSV members, required header columns) before
# it is accepted. Observed SHA-256 values are written to sha256.observed.tsv;
# when sources.tsv carries a sha256 it is enforced.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="epa_radnet_fixed_gamma_window_cpm_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
UA="openzl-public-datasets-radnet/1.0"

mkdir -p "$DOWNLOAD_DIR/zips" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

n_sources="$(tail -n +2 "$SOURCES" | grep -c .)"
expected_total="$(tail -n +2 "$SOURCES" | awk -F'\t' '{t+=$3} END{print t}')"
echo "sources=$n_sources expected_bytes=$expected_total"
[ "$n_sources" = "140" ] || { echo "FATAL: expected 140 sources, found $n_sources" >&2; exit 1; }

# Liveness: one-byte range GET on the first resource.
first_url="$(tail -n +2 "$SOURCES" | head -1 | cut -f6)"
curl -fsSL --max-time 60 --user-agent "$UA" --range 0-0 -o /dev/null "$first_url" \
  || { echo "FATAL: liveness check failed for $first_url" >&2; exit 1; }

validate_zip() {
  # $1 path, $2 station_key, $3 expected sha256 (may be empty); prints sha256.
  python3 -I - "$1" "$2" "$3" <<'PY'
import hashlib, re, sys, zipfile

path, station_key, expected_sha = sys.argv[1], sys.argv[2], sys.argv[3].strip().lower()
required = [
    "SAMPLE COLLECTION TIME",
    "GAMMA COUNT RATE R02 (CPM)",
    "GAMMA COUNT RATE R05 (CPM)",
]
h = hashlib.sha256()
with open(path, "rb") as fh:
    head = fh.read(4)
    if head != b"PK\x03\x04":
        raise SystemExit(f"not a zip (magic {head!r}): {path}")
    h.update(head)
    while block := fh.read(1 << 20):
        h.update(block)
digest = h.hexdigest()
if expected_sha and digest != expected_sha:
    raise SystemExit(f"sha256 mismatch {path}: expected {expected_sha} got {digest}")
with zipfile.ZipFile(path) as zf:
    bad = zf.testzip()
    if bad is not None:
        raise SystemExit(f"CRC failure in member {bad!r} of {path}")
    csvs = [
        info for info in zf.infolist()
        if not info.is_dir()
        and not info.filename.startswith("__MACOSX/")
        and not info.filename.rsplit("/", 1)[-1].startswith("._")
        and info.filename.lower().endswith(".csv")
    ]
    if not csvs:
        raise SystemExit(f"no CSV members in {path}")
    for info in csvs:
        base = info.filename.rsplit("/", 1)[-1]
        # Station names may carry '.', "'" or spaces (e.g. MN_ST._PAUL_2006.csv);
        # only require a printable basename ending in _YYYY.csv, optionally with
        # a browser-style copy suffix (e.g. 'NY_ALBANY_2024 (1).csv').
        if not re.fullmatch(r"[A-Za-z0-9][\x20-\x7e]*_\d{4}(?: \(\d+\))?\.csv", base) or "\\" in base:
            raise SystemExit(f"unexpected member name {info.filename!r} in {path}")
        with zf.open(info) as member:
            first = member.readline().decode("utf-8-sig", "replace").strip()
        cols = [" ".join(c.split()).upper() for c in first.split(",")]
        missing = [c for c in required if c not in cols]
        if missing:
            raise SystemExit(f"{path}:{info.filename} header lacks {missing}: {first[:200]!r}")
print(digest)
PY
}

observed="$DOWNLOAD_DIR/sha256.observed.tsv.part"
printf 'filename\tsize_bytes\tsha256\n' > "$observed"
fetched=0; cached=0
# NOTE: tab is IFS *whitespace* in bash, so `IFS=$'\t' read` collapses empty
# fields (blank sha256 column) and shifts the URL. Re-delimit with the
# non-whitespace unit separator \x1f, which preserves empty fields.
while IFS=$'\x1f' read -r key fn size sha lm url; do
  [ "$key" = "station_key" ] && continue
  case "$url" in https://www.epa.gov/*.zip) ;; *) echo "FATAL: bad url field for $key: '$url'" >&2; exit 1 ;; esac
  case "$size" in ''|*[!0-9]*) echo "FATAL: bad size field for $key: '$size'" >&2; exit 1 ;; esac
  dest="$DOWNLOAD_DIR/zips/$fn"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ] && digest="$(validate_zip "$dest" "$key" "$sha")"; then
    cached=$((cached + 1))
  else
    rm -f "$dest"
    part="$dest.part"
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" != "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        -o "$part" "$url"
    fi
    actual="$(stat -c %s "$part")"
    if [ "$actual" != "$size" ]; then
      echo "FATAL: size mismatch for $fn: expected $size got $actual" >&2
      exit 1
    fi
    digest="$(validate_zip "$part" "$key" "$sha")"
    mv "$part" "$dest"
    fetched=$((fetched + 1))
  fi
  printf '%s\t%s\t%s\n' "$fn" "$size" "$digest" >> "$observed"
  echo "ok $fn size=$size sha256=$digest"
done < <(awk -F'\t' 'BEGIN{OFS="\037"} {$1=$1; print}' "$SOURCES")
mv "$observed" "$DOWNLOAD_DIR/sha256.observed.tsv"

total="$(find "$DOWNLOAD_DIR/zips" -name '*.zip' -printf '%s\n' | awk '{t+=$1} END{print t}')"
count="$(find "$DOWNLOAD_DIR/zips" -name '*.zip' | wc -l)"
[ "$count" = "140" ] || { echo "FATAL: expected 140 zips, have $count" >&2; exit 1; }
[ "$total" = "$expected_total" ] || { echo "FATAL: total bytes $total != $expected_total" >&2; exit 1; }
echo "fetched=$fetched cached=$cached zips=$count bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
