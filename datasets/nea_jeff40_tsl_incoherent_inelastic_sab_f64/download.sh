#!/usr/bin/env bash
# Download the JEFF-4.0 thermal scattering law sub-library (OECD NEA Data Bank,
# record scmva-nqh68, CC-BY-4.0): one pinned zip plus the record metadata JSON.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nea_jeff40_tsl_incoherent_inelastic_sab_f64"
RECORD_ID="scmva-nqh68"
RECORD_URL="https://data.oecd-nea.org/api/records/$RECORD_ID"
ZIP_NAME="JEFF40-Evaluations-TSL.zip"
ZIP_URL="https://data.oecd-nea.org/api/records/$RECORD_ID/files/$ZIP_NAME/content"
EXPECTED_ZIP_BYTES=1517384729
EXPECTED_ZIP_MD5="13d22cd59f83368885ab2d86300b470a"
EXPECTED_MEMBERS_SHA256="147b76ae8a377121f4ba9b5ffeb288b9710a87b675415c7dfa4f08b3798ac269"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-4}"
UA="openzl-public-datasets-jeff40-tsl/1.0"

DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID record=$RECORD_ID"

# 1) Record metadata: license, file identity, size and checksum.
record="$DOWNLOAD_DIR/record_$RECORD_ID.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 180 --max-filesize 5000000 --user-agent "$UA" \
  --header "Accept: application/json" --output "$record.part" "$RECORD_URL"
mv "$record.part" "$record"
python3 -I - "$record" "$ZIP_NAME" "$EXPECTED_ZIP_BYTES" "$EXPECTED_ZIP_MD5" <<'PY'
import json, sys
rec = json.load(open(sys.argv[1], encoding="utf-8"))
name, size, md5 = sys.argv[2], int(sys.argv[3]), sys.argv[4]
md = rec["metadata"]
assert rec["id"] == "scmva-nqh68" and rec.get("is_published") is True, "unexpected record identity"
assert md["title"] == "JEFF-4.0 Evaluated Data: thermal scattering law data", md["title"]
assert md["publication_date"] == "2025-06-18", md["publication_date"]
rights = [r.get("id") for r in md.get("rights", [])]
assert rights == ["cc-by-4.0"], f"rights changed: {rights}"
entries = rec["files"]["entries"]
assert list(entries) == [name], f"record files changed: {list(entries)}"
e = entries[name]
assert e["size"] == size and e["checksum"] == f"md5:{md5}", (e["size"], e["checksum"])
print(f"record_ok title={md['title']!r} rights={rights} doi={rec['pids']['doi']['identifier']} size={size} md5={md5}")
PY

# 2) The zip. The NEA content endpoint ignores HTTP Range (a range request
# returns 200 with the whole file), so a transfer cannot be resumed: every
# attempt starts from an empty .part file. A stall guard replaces --max-time.
zip="$DOWNLOAD_DIR/$ZIP_NAME"
zip_ok() {
  [ -f "$1" ] || return 1
  [ "$(stat -c %s "$1")" = "$EXPECTED_ZIP_BYTES" ] || return 1
  printf '%s  %s\n' "$EXPECTED_ZIP_MD5" "$1" | md5sum --check --status
}
if zip_ok "$zip" && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit path=$zip"
else
  rm -f "$zip"
  attempt=1
  while :; do
    rm -f "$zip.part"
    echo "[$(date -Is)] attempt $attempt/$MAX_ATTEMPTS url=$ZIP_URL expected_bytes=$EXPECTED_ZIP_BYTES"
    if curl --fail --location --silent --show-error \
         --speed-limit 1024 --speed-time 300 --connect-timeout 60 \
         --max-filesize 1600000000 --user-agent "$UA" \
         --output "$zip.part" "$ZIP_URL"; then
      if zip_ok "$zip.part"; then
        mv "$zip.part" "$zip"
        break
      fi
      echo "attempt $attempt: payload size/md5 mismatch (bytes=$(stat -c %s "$zip.part" 2>/dev/null || echo 0))"
    else
      echo "attempt $attempt: curl failed rc=$? bytes=$(stat -c %s "$zip.part" 2>/dev/null || echo 0)"
    fi
    rm -f "$zip.part"
    if [ "$attempt" -ge "$MAX_ATTEMPTS" ]; then
      echo "FATAL: zip download failed after $MAX_ATTEMPTS attempts" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    sleep 30
  done
fi

# 3) Semantic validation of the archive (central directory only, plus one
# small member decoded through the recipe's ENDF reader).
python3 -I - "$zip" "$RECIPE_DIR/scripts/expected_top_level_members.txt" "$EXPECTED_MEMBERS_SHA256" "$RECIPE_DIR/scripts" <<'PY'
import hashlib, sys, zipfile
zpath, members_path, members_sha, scripts = sys.argv[1:5]
raw = open(members_path, "rb").read()
assert hashlib.sha256(raw).hexdigest() == members_sha, "pinned member list file changed"
expected = raw.decode("ascii").split()
with zipfile.ZipFile(zpath) as zf:
    infos = zf.infolist()
    names = [i.filename for i in infos]
    jeff = [n for n in names if n.endswith(".jeff")]
    top = sorted(n for n in names if "/" not in n)
    assert len(infos) == 1029, f"entry count {len(infos)} != 1029"
    assert len(jeff) == 898, f".jeff count {len(jeff)} != 898"
    assert top == expected, f"top-level members differ: missing={sorted(set(expected)-set(top))} extra={sorted(set(top)-set(expected))}"
    top_bytes = sum(zf.getinfo(n).file_size for n in top)
    sys.path.insert(0, scripts)
    import endf_tsl
    with zf.open("tsl_H_CH4-solid.jeff") as fh:
        r = endf_tsl.read_mt4_first_temperature(endf_tsl.iter_text_lines(fh))
    assert r["has_mt4"] and len(r["values"]) >= 1000, "probe member lacks a usable MF7/MT4 table"
print(f"zip_ok entries={len(infos)} jeff={len(jeff)} top_level={len(top)} top_level_uncompressed={top_bytes} "
      f"probe=tsl_H_CH4-solid.jeff MAT={r['mat']} LLN={r['lln']} LASYM={r['lasym']} T0={r['temperature_k']} values={len(r['values'])}")
PY
echo "zip_sha256=$(sha256sum "$zip" | cut -d' ' -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
