#!/usr/bin/env bash
# Download the pinned public MagIC contributions listed in sources.tsv.
#  1. DataCite rights listing for every 10.7288/V4/MAGIC/* DOI (7 small JSON
#     pages); every pinned contribution must still declare cc-by-4.0.
#  2. One zip per pinned contribution from the EarthRef FIESTA API
#     (download?id=<id>&only_latest=true), validated by scripts/check_zip.py:
#     real zip, CRC-clean member <id>/magic_contribution_<id>.txt, contribution
#     block id equal to the pin (the printed version is recorded only, since
#     the search API version counter and the file version can disagree). The endpoint ignores Range and its
#     zips embed the request time, so whole small zips are fetched and the
#     sha256 of the extracted member is recorded in download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="magic_paleomag_measurement_magn_moment_f32"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
ZIP_DIR="$DOWNLOAD_DIR/contributions"
STATE_DIR="$DOWNLOAD_DIR/state"
DC_DIR="$DOWNLOAD_DIR/datacite"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-magic-measurements/1.0"
PARALLEL="${MAGIC_PARALLEL:-3}"
EXPECTED_PINNED=2320
MAX_REJECTED=46   # 2% of the pinned list may be withdrawn/unavailable

mkdir -p "$ZIP_DIR" "$STATE_DIR" "$DC_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID parallel=$PARALLEL"

pinned="$(tail -n +2 "$RECIPE_DIR/sources.tsv" | grep -c .)"
[ "$pinned" = "$EXPECTED_PINNED" ] || { echo "FATAL: sources.tsv has $pinned rows, expected $EXPECTED_PINNED" >&2; exit 1; }

# ---- 1. DataCite rights listing ------------------------------------------
if [ ! -s "$DC_DIR/complete" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$DC_DIR"/page_*.json "$DC_DIR/complete"
  url='https://api.datacite.org/dois?query=doi%3A10.7288%2FV4%2FMAGIC%2F%2A&page%5Bsize%5D=1000&page%5Bcursor%5D=1&fields%5Bdois%5D=doi%2CrightsList%2Cversion%2Curl'
  page=0
  while [ -n "$url" ]; do
    page=$((page + 1))
    out="$DC_DIR/page_$(printf %03d "$page").json"
    curl --fail --silent --show-error --location --retry 6 --retry-delay 5 --retry-all-errors \
      --max-time 300 --user-agent "$UA" --output "$out" "$url"
    url="$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["links"].get("next","") if d.get("data") else "")' "$out")"
    [ "$page" -lt 50 ] || { echo "FATAL: too many DataCite pages" >&2; exit 1; }
  done
  echo "datacite_pages=$page"
  echo "$page" > "$DC_DIR/complete"
fi

python3 -I - "$RECIPE_DIR/sources.tsv" "$DC_DIR" "$DOWNLOAD_DIR/licensed.tsv" <<'PY'
import glob, json, sys
sources, dc_dir, out = sys.argv[1:4]
rights, total = {}, None
for p in sorted(glob.glob(f"{dc_dir}/page_*.json")):
    d = json.load(open(p, encoding="utf-8"))
    total = d.get("meta", {}).get("total", total)
    for it in d.get("data", []):
        a = it["attributes"]
        doi = a["doi"].lower()
        if doi.startswith("10.7288/v4/magic/"):
            rights[int(doi.rsplit("/", 1)[1])] = sorted(
                str(r.get("rightsIdentifier", "")).lower() for r in a.get("rightsList") or [])
if total is None or len(rights) != int(total):
    raise SystemExit(f"FATAL: DataCite listing incomplete ({len(rights)} vs meta.total {total})")
rows = [l.rstrip("\n").split("\t") for l in open(sources, encoding="utf-8")][1:]
ok, bad = [], []
for r in rows:
    (ok if rights.get(int(r[0])) == ["cc-by-4.0"] else bad).append(r)
with open(out, "w", encoding="utf-8") as fh:
    for r in ok:
        fh.write(f"{r[0]}\t{r[1]}\n")
print(f"datacite_dois={len(rights)} pinned={len(rows)} cc_by_4_0={len(ok)} not_cc_by={len(bad)} {[r[0] for r in bad][:20]}")
if len(bad) > len(rows) // 50:
    raise SystemExit("FATAL: too many pinned contributions lost their cc-by-4.0 rightsList")
PY

# ---- 2. contribution zips --------------------------------------------------
export ZIP_DIR STATE_DIR RECIPE_DIR UA
set +e
xargs -P "$PARALLEL" -L 1 bash "$RECIPE_DIR/scripts/fetch_contribution.sh" < "$DOWNLOAD_DIR/licensed.tsv"
xargs_rc=$?
set -e
if [ "$xargs_rc" != 0 ]; then
  echo "FATAL: some fetches hit transport failures (xargs rc=$xargs_rc); re-run to resume" >&2
  exit 1
fi

# ---- 3. plan / accounting -------------------------------------------------
plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'contribution_id\tsearch_version\turl_variant\tzip_bytes\tmember\tmember_bytes\tmember_sha256\tmembers_in_zip\tfile_version\turl\n' > "$plan.tmp"
rejected="$DOWNLOAD_DIR/rejected.tsv"
: > "$rejected"
n_ok=0; n_rej=0; n_missing=0; zip_bytes=0
while IFS=$'\t' read -r cid version; do
  if [ -s "$STATE_DIR/$cid.ok" ] && [ -s "$ZIP_DIR/$cid.zip" ]; then
    cat "$STATE_DIR/$cid.ok" >> "$plan.tmp"
    n_ok=$((n_ok + 1))
    zip_bytes=$((zip_bytes + $(stat -c %s "$ZIP_DIR/$cid.zip")))
  elif [ -s "$STATE_DIR/$cid.rejected" ]; then
    cat "$STATE_DIR/$cid.rejected" >> "$rejected"
    n_rej=$((n_rej + 1))
  else
    n_missing=$((n_missing + 1))
    echo "missing id=$cid" >&2
  fi
done < "$DOWNLOAD_DIR/licensed.tsv"
mv "$plan.tmp" "$plan"
echo "validated=$n_ok rejected_or_unavailable=$n_rej missing=$n_missing zip_bytes=$zip_bytes"
[ "$n_missing" = 0 ] || { echo "FATAL: $n_missing pinned contributions not fetched; re-run to resume" >&2; exit 1; }
[ "$n_rej" -le "$MAX_REJECTED" ] || { echo "FATAL: $n_rej pinned contributions rejected/unavailable" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID"
