#!/usr/bin/env bash
# Download the JEFF-4.0 proton sub-library for stable targets (OECD NEA Data
# Bank, record h1k1t-vfy36, CC-BY-4.0): one pinned zip plus the record JSON.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nea_jeff40_proton_stable_mf6_kalbach_emission_spectrum_f64"
RECORD_ID="h1k1t-vfy36"
RECORD_URL="https://data.oecd-nea.org/api/records/$RECORD_ID"
ZIP_NAME="JEFF40-Evaluations-Proton-Stable.zip"
ZIP_URL="https://data.oecd-nea.org/api/records/$RECORD_ID/files/$ZIP_NAME/content"
EXPECTED_ZIP_BYTES=199066952
EXPECTED_ZIP_MD5="4c71d97d1004f96175fede1db4a1cb46"
EXPECTED_ZIP_SHA256="70c0ec80555eb976889f8e0c642d4a80fc08e2be5bb65e7801d686d9e92fca86"
EXPECTED_MEMBERS_SHA256="0e2c620936e241156ec462859c58a2bf0b163aec6328cbbc0b4134b34ac7fdc8"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-6}"
UA="openzl-public-datasets-jeff40-proton/1.0"

DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID record=$RECORD_ID"

# 1) Record metadata: title, license, file identity, size and checksum.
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
assert rec["id"] == "h1k1t-vfy36" and rec.get("is_published") is True, "unexpected record identity"
assert md["title"] == "JEFF-4.0 Evaluated Data: proton data for stable targets", md["title"]
assert md["publication_date"] == "2025-06-18", md["publication_date"]
rights = [r.get("id") for r in md.get("rights", [])]
assert rights == ["cc-by-4.0"], f"rights changed: {rights}"
entries = rec["files"]["entries"]
assert list(entries) == [name], f"record files changed: {list(entries)}"
e = entries[name]
assert e["size"] == size and e["checksum"] == f"md5:{md5}", (e["size"], e["checksum"])
print(f"record_ok title={md['title']!r} rights={rights} doi={rec['pids']['doi']['identifier']} size={size} md5={md5}")
PY

# 2) The zip. The NEA content endpoint ignores HTTP Range (a ranged request
# returns 200 with the whole file), so a transfer cannot be resumed with -C -:
# every attempt restarts into an empty .part file. A stall guard
# (--speed-limit/--speed-time) replaces --max-time.
zip="$DOWNLOAD_DIR/$ZIP_NAME"
zip_ok() {
  [ -f "$1" ] || return 1
  [ "$(stat -c %s "$1")" = "$EXPECTED_ZIP_BYTES" ] || return 1
  printf '%s  %s\n' "$EXPECTED_ZIP_MD5" "$1" | md5sum --check --status || return 1
  printf '%s  %s\n' "$EXPECTED_ZIP_SHA256" "$1" | sha256sum --check --status
}
if zip_ok "$zip" && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit path=$zip"
else
  rm -f "$zip"
  attempt=1
  while :; do
    rm -f "$zip.part"
    echo "[$(date -Is)] attempt $attempt/$MAX_ATTEMPTS url=$ZIP_URL expected_bytes=$EXPECTED_ZIP_BYTES"
    rc=0
    curl --fail --location --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --max-filesize 250000000 --user-agent "$UA" \
      --output "$zip.part" "$ZIP_URL" || rc=$?
    if [ "$rc" = 0 ]; then
      if zip_ok "$zip.part"; then
        mv "$zip.part" "$zip"
        break
      fi
      echo "attempt $attempt: payload size/md5/sha256 mismatch (bytes=$(stat -c %s "$zip.part" 2>/dev/null || echo 0))"
    else
      echo "attempt $attempt: curl failed rc=$rc bytes=$(stat -c %s "$zip.part" 2>/dev/null || echo 0)"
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

# 3) Semantic validation: pinned member list (central directory) and a decode
# of one small member through the recipe's MF6/MT5 reader.
python3 -I - "$zip" "$RECIPE_DIR/scripts/expected_members.txt" "$EXPECTED_MEMBERS_SHA256" "$RECIPE_DIR/scripts" <<'PY'
import hashlib, sys, zipfile
zpath, members_path, members_sha, scripts = sys.argv[1:5]
raw = open(members_path, "rb").read()
assert hashlib.sha256(raw).hexdigest() == members_sha, "pinned member list file changed"
expected = raw.decode("ascii").split()
assert len(expected) == 288
with zipfile.ZipFile(zpath) as zf:
    names = sorted(zf.namelist())
    assert names == expected, f"members differ: missing={sorted(set(expected)-set(names))[:10]} extra={sorted(set(names)-set(expected))[:10]}"
    total = sum(i.file_size for i in zf.infolist())
    sys.path.insert(0, scripts)
    import endf_mf6
    probe = "p_13-Al-027g.jeff"
    with zf.open(probe) as fh:
        r = endf_mf6.read_mf6_mt5(endf_mf6.iter_text_lines(fh))
    assert r["has_mf6_mt5"] and len(r["b0"]) >= 1000, "probe member lacks usable MF6/MT5 Kalbach data"
    assert sorted(z[0] for z in r["lang2_subsections"]) == [1, 1001, 1002, 1003, 2003, 2004], r["lang2_subsections"]
print(f"zip_ok members={len(names)} uncompressed={total} probe={probe} MAT={r['mat']} NK={r['nk']} "
      f"kalbach_tuples={len(r['b0'])} lang2_products={[z[0] for z in r['lang2_subsections']]}")
PY
echo "zip_sha256=$(sha256sum "$zip" | cut -d' ' -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
