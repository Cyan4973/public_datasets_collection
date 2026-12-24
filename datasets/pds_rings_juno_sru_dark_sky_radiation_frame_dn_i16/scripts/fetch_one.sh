#!/usr/bin/env bash
# Fetch and validate one SRU EDR frame (label + FITS).  Called by download.sh
# as: fetch_one.sh <rel_dir> <product_id>; needs DOWNLOAD_DIR, RECIPE_DIR,
# BASE_URL, UA in the environment.  Skips files already validated; resumes
# partial .part files with curl -C -.
set -euo pipefail
rel_dir="$1"
product="$2"
PY="$RECIPE_DIR/scripts/sru.py"
INV="$RECIPE_DIR/frames.tsv"
CURL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")
lbl="$DOWNLOAD_DIR/lbl/$product.LBL"
fit="$DOWNLOAD_DIR/fit/$product.FIT"

if [ ! -f "$lbl" ] || ! python3 -I "$PY" check-label --inventory "$INV" --label "$lbl" --product "$product" >/dev/null 2>&1; then
  rm -f "$lbl" "$lbl.part"
  "${CURL[@]}" --output "$lbl.part" "$BASE_URL/$rel_dir/$product.LBL"
  if ! python3 -I "$PY" check-label --inventory "$INV" --label "$lbl.part" --product "$product"; then
    rm -f "$lbl.part"
    echo "FATAL: label $product failed validation" >&2
    exit 1
  fi
  mv "$lbl.part" "$lbl"
fi

if [ -f "$fit" ] && python3 -I "$PY" check-fit --inventory "$INV" --fit "$fit" --label "$lbl" --product "$product" >/dev/null 2>&1; then
  echo "have $product"
  exit 0
fi
rm -f "$fit"
ok=0
for attempt in 1 2 3; do
  "${CURL[@]}" --continue-at - --output "$fit.part" "$BASE_URL/$rel_dir/$product.FIT" || true
  if [ -f "$fit.part" ] && python3 -I "$PY" check-fit --inventory "$INV" --fit "$fit.part" --label "$lbl" --product "$product"; then
    ok=1
    break
  fi
  echo "attempt $attempt for $product failed validation; refetching from scratch" >&2
  rm -f "$fit.part"
  sleep 5
done
if [ "$ok" != 1 ]; then
  echo "FATAL: $product.FIT failed validation" >&2
  exit 1
fi
mv "$fit.part" "$fit"
echo "ok $product $(stat -c %s "$fit")"
