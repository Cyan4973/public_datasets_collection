#!/usr/bin/env bash
# Download the JEFF-4.0 neutron sub-library (OECD NEA Data Bank, record
# e9ajn-a3p20, DOI 10.82555/e9ajn-a3p20, CC-BY-4.0): one pinned zip plus the
# record metadata JSON.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nea_jeff40_neutron_mf33_relative_covariance_f64"
RECORD_ID="e9ajn-a3p20"
RECORD_URL="https://data.oecd-nea.org/api/records/$RECORD_ID"
ZIP_NAME="JEFF40-Evaluations-Neutron-593.zip"
ZIP_URL="https://data.oecd-nea.org/api/records/$RECORD_ID/files/$ZIP_NAME/content"
EXPECTED_ZIP_BYTES=608170633
EXPECTED_ZIP_MD5="51d00ee7bf1491d428f9b30a9782e41d"
EXPECTED_ZIP_SHA256="202c43e8bbea9ed530b6368cc7ef9fc919776e87bc79db5d4bbde937a999472f"
EXPECTED_MEMBERS_SHA256="34d8e3afcb1f3f6396477f1d094c90eb32f435b6bcc0a36c837b0e9dfabb7cb7"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-4}"
UA="openzl-public-datasets-jeff40-neutron-mf33/1.0"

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
assert rec["id"] == "e9ajn-a3p20" and rec.get("is_published") is True, "unexpected record identity"
assert md["title"] == "JEFF-4.0 Evaluated Data: neutron data", md["title"]
assert md["publication_date"] == "2025-06-19", md["publication_date"]
rights = [r.get("id") for r in md.get("rights", [])]
assert rights == ["cc-by-4.0"], f"rights changed: {rights}"
assert rec["pids"]["doi"]["identifier"] == "10.82555/e9ajn-a3p20"
entries = rec["files"]["entries"]
assert list(entries) == [name], f"record files changed: {list(entries)}"
e = entries[name]
assert e["size"] == size and e["checksum"] == f"md5:{md5}", (e["size"], e["checksum"])
print(f"record_ok title={md['title']!r} rights={rights} doi={rec['pids']['doi']['identifier']} size={size} md5={md5}")
PY

# 2) The zip. The NEA content endpoint ignores HTTP Range (a ranged GET
# returns 200 with the whole body), so `curl -C -` cannot resume: every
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
    rc=0
    curl --fail --location --silent --show-error \
         --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
         --max-filesize 700000000 --user-agent "$UA" \
         --output "$zip.part" "$ZIP_URL" || rc=$?
    if [ "$rc" = 0 ] && zip_ok "$zip.part"; then
      mv "$zip.part" "$zip"
      break
    fi
    echo "attempt $attempt: rc=$rc bytes=$(stat -c %s "$zip.part" 2>/dev/null || echo 0) (size/md5 mismatch or transfer error)"
    rm -f "$zip.part"
    if [ "$attempt" -ge "$MAX_ATTEMPTS" ]; then
      echo "FATAL: zip download failed after $MAX_ATTEMPTS attempts" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    sleep 30
  done
fi

# 3) Semantic validation: central directory equals the pinned 593-name list,
# and one known covariance-bearing member (Fe-56) decompresses with a good CRC
# and carries MF33 lines.
python3 -I - "$zip" "$RECIPE_DIR/scripts/expected_members.txt" "$EXPECTED_MEMBERS_SHA256" <<'PY'
import hashlib, sys, zipfile
zpath, members_path, members_sha = sys.argv[1:4]
raw = open(members_path, "rb").read()
assert hashlib.sha256(raw).hexdigest() == members_sha, "pinned member list file changed"
expected = raw.decode("ascii").split()
with zipfile.ZipFile(zpath) as zf:
    names = sorted(zf.namelist())
    assert names == expected, f"members differ: missing={sorted(set(expected)-set(names))[:10]} extra={sorted(set(names)-set(expected))[:10]}"
    total = sum(i.file_size for i in zf.infolist())
    probe = "n_26-Fe-056g.jeff"
    n33 = 0
    with zf.open(probe) as fh:  # reading to EOF checks the member CRC
        for line in fh:
            if line[70:72] == b"33":
                n33 += 1
    assert n33 > 1000, f"{probe}: only {n33} MF33 lines"
print(f"zip_ok members={len(names)} uncompressed={total} probe={probe} mf33_lines={n33}")
PY
got_sha="$(sha256sum "$zip" | cut -d' ' -f1)"
echo "zip_sha256=$got_sha"
[ "$got_sha" = "$EXPECTED_ZIP_SHA256" ] || { echo "FATAL: zip sha256 $got_sha != pinned $EXPECTED_ZIP_SHA256" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID"
