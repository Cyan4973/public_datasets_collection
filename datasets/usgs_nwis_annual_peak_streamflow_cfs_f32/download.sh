#!/usr/bin/env bash
# Fetch the USGS NWIS peak-flow file, one state retrieval per jurisdiction
# (50 states + DC + PR, states.tsv), as RDB text from the legacy nwis/peak
# service. Each response is validated (HTTP 200, text/plain, RDB header with
# agency_cd/site_no/peak_dt/peak_va/peak_cd, width row, non-zero usable rows)
# before it is kept. Re-runs skip states whose stored file still validates.
#
# Legacy NWIS pages are being retired in favor of api.waterdata.usgs.gov. If
# nwis/peak stops answering with RDB (redirect, HTML page, retirement notice),
# this script FAILS; it deliberately does not substitute another API shape.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_nwis_annual_peak_streamflow_cfs_f32"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-usgs-peakflow-f32/1.0"
PY="$RECIPE_DIR/scripts/peakflow.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PY" selftest

# License evidence (non-fatal: usgs.gov sometimes answers bots with 403).
RIGHTS_URL="https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits"
RIGHTS_FILE="$DOWNLOAD_DIR/usgs_copyrights_and_credits.html"
if curl --fail --silent --show-error --location --retry 3 --retry-delay 5 \
     --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
     --output "$RIGHTS_FILE.part" "$RIGHTS_URL"; then
  mv "$RIGHTS_FILE.part" "$RIGHTS_FILE"
  python3 -I - "$RIGHTS_FILE" <<'PY' || echo "WARNING: rights page fetched but public-domain sentence not found (non-fatal; cite $RIGHTS_URL)"
import html, re, sys
from pathlib import Path
text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
text = re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))).lower()
needle = "usgs-authored or produced data and information are considered to be in the u.s. public domain"
if needle not in text:
    raise SystemExit(1)
print("rights_validation=ok")
PY
else
  rm -f "$RIGHTS_FILE.part"
  echo "WARNING: could not fetch $RIGHTS_URL (non-fatal license evidence)"
fi

fetched=0
skipped=0
while IFS=$'\t' read -r st name; do
  [[ "$st" == "state_cd" || -z "$st" ]] && continue
  out="$DOWNLOAD_DIR/$st.rdb"
  if [[ -s "$out" ]] && python3 -I "$PY" check-rdb --file "$out" >/dev/null 2>&1; then
    echo "skip $st ($name): stored file validates"
    skipped=$((skipped + 1))
    continue
  fi
  url="https://nwis.waterdata.usgs.gov/nwis/peak?state_cd=${st}&group_key=NONE&format=rdb"
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"
    meta="$(curl --silent --show-error --retry 5 --retry-delay 10 --retry-all-errors \
              --connect-timeout 60 --speed-limit 512 --speed-time 300 \
              --user-agent "$UA" --output "$out.part" \
              --write-out '%{http_code}\t%{content_type}\t%{redirect_url}' "$url")" || meta="curl_error"
    code="${meta%%$'\t'*}"
    if [[ "$code" == "200" ]]; then
      ctype="$(printf '%s' "$meta" | cut -f2)"
      if [[ "$ctype" != text/plain* ]]; then
        echo "FATAL: $st returned content-type '$ctype' instead of text/plain RDB."
        echo "       The legacy nwis/peak service may have been retired or changed; not substituting another API."
        head -c 400 "$out.part" || true
        exit 1
      fi
      if python3 -I "$PY" check-rdb --file "$out.part"; then
        mv "$out.part" "$out"
        ok=1
        break
      fi
      echo "FATAL: $st returned HTTP 200 but the payload is not a valid peak-flow RDB file."
      head -c 400 "$out.part" || true
      exit 1
    elif [[ "$code" =~ ^3 ]]; then
      echo "FATAL: $st redirected ($meta). The legacy nwis/peak service appears retired; not following."
      exit 1
    elif [[ "$code" =~ ^4 && "$code" != "429" ]]; then
      echo "FATAL: $st returned HTTP $code ($meta)."
      exit 1
    fi
    echo "retry $st attempt $attempt failed ($meta); sleeping"
    sleep $((attempt * 20))
  done
  if [[ "$ok" != 1 ]]; then
    echo "FATAL: $st could not be fetched after retries"
    exit 1
  fi
  fetched=$((fetched + 1))
  sleep 2
done < "$RECIPE_DIR/states.tsv"
rm -f "$DOWNLOAD_DIR"/*.part

python3 -I "$PY" inventory --states "$RECIPE_DIR/states.tsv" --download-dir "$DOWNLOAD_DIR"
echo "fetched=$fetched skipped=$skipped"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
