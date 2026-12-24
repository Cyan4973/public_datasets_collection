#!/usr/bin/env bash
# Download the three pinned IBM Plex release zips (Sans 1.3.6, Sans Condensed
# 2.3.1, Serif 2.0.0) from GitHub releases and validate size, SHA-256, zip
# integrity, the bundled OFL 1.1 license text and the expected static .otf set.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ibm_plex_adobe_source_otf_gpos_pair_kerning_xadvance_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-plex-gpos-kerning/1.0"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

while IFS=$'\t' read -r rid fname size sha prefix n_otf url; do
  case "$rid" in ''|\#*) continue ;; esac
  out="$DOWNLOAD_DIR/$fname"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ] \
     && printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "cache_hit resource=$rid path=$out"
  else
    rm -f "$out"
    echo "downloading resource=$rid url=$url expected_bytes=$size"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$url"
    actual="$(wc -c < "$out.part" | tr -d ' ')"
    if [ "$actual" != "$size" ]; then
      echo "FATAL: $fname size mismatch expected=$size actual=$actual" >&2
      rm -f "$out.part"
      exit 1
    fi
    printf '%s  %s\n' "$sha" "$out.part" | sha256sum --check --status || {
      echo "FATAL: $fname SHA-256 mismatch (expected $sha)" >&2
      rm -f "$out.part"
      exit 1
    }
    mv "$out.part" "$out"
  fi
  python3 -I - "$out" "$prefix" "$n_otf" <<'PY'
import sys, zipfile
path, prefix, n_otf = sys.argv[1], sys.argv[2], int(sys.argv[3])
zf = zipfile.ZipFile(path)
bad = zf.testzip()
if bad is not None:
    raise SystemExit(f"FATAL: corrupt zip member {bad} in {path}")
lic = zf.read(prefix.split("/")[0] + "/LICENSE.txt").decode("utf-8")
if "SIL Open Font License, Version 1.1" not in lic or "IBM Corp." not in lic:
    raise SystemExit(f"FATAL: {path}: bundled LICENSE.txt is not the IBM Plex OFL 1.1 text")
otfs = [n for n in zf.namelist() if n.startswith(prefix) and n.endswith(".otf") and "/" not in n[len(prefix):]]
if len(otfs) != n_otf:
    raise SystemExit(f"FATAL: {path}: {len(otfs)} static OTF members, expected {n_otf}")
for n in otfs:
    if zf.read(n)[:4] != b"OTTO":
        raise SystemExit(f"FATAL: {n} is not a CFF OpenType font")
print(f"zip_ok path={path} static_otf={len(otfs)} license=OFL-1.1")
PY
done < "$RECIPE_DIR/scripts/resources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
