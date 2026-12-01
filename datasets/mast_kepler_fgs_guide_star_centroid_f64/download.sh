#!/usr/bin/env bash
# Fetch the Kepler FGS flux-and-centroid tarballs for quarters 5 and 10, the ancillary FGS
# reference catalogue, and the NASA science-data license page. Resumable; validates sizes,
# checksums, gzip integrity and the tar/CSV schema of every member.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_kepler_fgs_guide_star_centroid_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INVENTORY="$DOWNLOAD_DIR/download_inventory.tsv"
BASE="https://archive.stsci.edu/missions/kepler/fgs/flc"
LICENSE_URL="https://science.data.nasa.gov/about/license"
UA="openzl-public-datasets/1.0"

ANC_NAME="kplr-anc-2017013163000.txt"
ANC_SIZE=45607
ANC_SHA256="4b8bea394d08110141bb7604a7a884dcef754935adcc9d7a183bc9f8b51f817b"

# quarter size sha256 (both pinned from the first full download, 2026-11-30)
QUARTERS=(
  "05 210120765 75bc9a4b0848a42f47cf986cae91e11e390fb54838fdab656b72ed2462c931d2"
  "10 214212935 6d5217cdab79d4793641febeea9f03db08a1877bd7d7e985d6f4208b36fc10f2"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# License evidence (small page; refreshed each run, validated by phrase).
license="$DOWNLOAD_DIR/nasa_science_data_license.html"
curl --fail --silent --show-error --location --retry 5 --retry-all-errors --retry-delay 3 \
  --connect-timeout 30 --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
  --output "$license.part" "$LICENSE_URL"
mv "$license.part" "$license"
python3 -I - "$license" <<'PY'
import html, re, sys
text = re.sub(r"<[^>]+>", " ", html.unescape(open(sys.argv[1], errors="replace").read()))
text = re.sub(r"\s+", " ", text).lower()
for phrase in ("licensed as creative commons zero",
               "engineering, calibration, and auxiliary data",
               "no restrictions on the usage of these data"):
    if phrase not in text:
        raise SystemExit(f"NASA license page lacks expected phrase: {phrase!r}")
print("NASA science data CC0 statement validated")
PY

# Ancillary FGS reference catalogue (small, pinned by SHA-256).
anc="$DOWNLOAD_DIR/$ANC_NAME"
if [[ ! -f "$anc" ]] || [[ "$(sha256sum "$anc" | awk '{print $1}')" != "$ANC_SHA256" ]]; then
  curl --fail --silent --show-error --location --retry 5 --retry-all-errors --retry-delay 3 \
    --connect-timeout 30 --max-time 300 --user-agent "$UA" --output "$anc.part" "$BASE/$ANC_NAME"
  mv "$anc.part" "$anc"
fi
[[ "$(stat -c %s "$anc")" == "$ANC_SIZE" ]] || { echo "ancillary size mismatch" >&2; exit 1; }
got="$(sha256sum "$anc" | awk '{print $1}')"
[[ "$got" == "$ANC_SHA256" ]] || { echo "ancillary sha256 mismatch: $got" >&2; rm -f "$anc"; exit 1; }
# The catalogue uses CRLF line endings; strip the CR before comparing.
head -1 "$anc" | tr -d '\r' | grep -qx '# Kepler Ancillary FGS Reference Data' || { echo "ancillary header unexpected" >&2; exit 1; }
echo "ancillary $ANC_NAME ok"

printf 'resource\tsize_bytes\tsha256\n' > "$INVENTORY.part"
printf '%s\t%s\t%s\n' "$ANC_NAME" "$ANC_SIZE" "$ANC_SHA256" >> "$INVENTORY.part"
total=$ANC_SIZE
for entry in "${QUARTERS[@]}"; do
  read -r q size sha <<< "$entry"
  name="kplr-flc-q$q-xx.txt.tar.gz"
  target="$DOWNLOAD_DIR/$name"
  part="$target.part"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "reuse $name"
  else
    rm -f "$target"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then rm -f "$part"; fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
      echo "fetch $name ($size bytes)"
      curl --fail --location --silent --show-error -C - \
        --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --output "$part" "$BASE/$name"
    fi
    got="$(stat -c %s "$part")"
    [[ "$got" == "$size" ]] || { echo "size mismatch $name got=$got expected=$size" >&2; exit 1; }
    mv "$part" "$target"
  fi
  got_sha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ -n "$sha" && "$got_sha" != "$sha" ]]; then
    echo "SHA-256 mismatch $name got=$got_sha expected=$sha; removed" >&2
    rm -f "$target"
    exit 1
  fi
  [[ -n "$sha" ]] || echo "NOTE: $name sha256=$got_sha (not yet pinned)"
  if ! gzip -t "$target"; then
    echo "gzip integrity failure $name; removed" >&2
    rm -f "$target"
    exit 1
  fi
  python3 -I "$RECIPE_DIR/scripts/fgs.py" check-archive "$target" "$q"
  printf '%s\t%s\t%s\n' "$name" "$size" "$got_sha" >> "$INVENTORY.part"
  total=$((total + size))
done

mv "$INVENTORY.part" "$INVENTORY"
echo "downloaded_bytes=$total (plus license page)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
