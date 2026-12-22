#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sg15_oncvpsp_upf_beta_projector_f64"
BASE_URL="http://quantum-simulation.org/potentials/sg15_oncv"
ARCHIVE_NAME="sg15_oncv_upf_2020-02-06.tar.gz"
ARCHIVE_URL="$BASE_URL/$ARCHIVE_NAME"
LICENSE_URL="$BASE_URL/index.htm"
EXPECTED_ARCHIVE_BYTES=5994386
EXPECTED_ARCHIVE_SHA256="3f3bd74aa5d6e0b038218a6051bb99ed9469dc03d0f05b3ec8a523f0f7a7dff0"
EXPECTED_MEMBERS=219
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-sg15-oncv/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Library landing page (license statement), small.
page="$DOWNLOAD_DIR/index.htm"
rm -f "$page.part"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 1000000 \
  --user-agent "$UA" --output "$page.part" "$LICENSE_URL"
mv "$page.part" "$page"
python3 -I - "$page" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="latin-1").read()
flat = " ".join(re.sub(r"<[^>]*>", " ", text).split())
for needle in (
    "SG15 potentials are distributed under a Creative Commons Attribution-ShareAlike 4.0 license (CC BY-SA 4.0)",
    "sg15_oncv_upf_2020-02-06.tar.gz",
):
    if needle not in flat:
        raise SystemExit(f"FATAL: landing page lacks expected text: {needle!r}")
print("landing_page_license_ok=1 license=CC-BY-SA-4.0")
PY
sha256sum "$page"

# 2. Pinned UPF tarball (6 MB, resumable).
archive="$DOWNLOAD_DIR/$ARCHIVE_NAME"
if [ -s "$archive" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit path=$archive"
else
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$archive" "$archive.part"
  fi
  echo "downloading url=$ARCHIVE_URL expected_bytes=$EXPECTED_ARCHIVE_BYTES"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$archive.part" "$ARCHIVE_URL"
  mv "$archive.part" "$archive"
fi

actual_bytes="$(wc -c < "$archive" | tr -d ' ')"
if [ "$actual_bytes" != "$EXPECTED_ARCHIVE_BYTES" ]; then
  echo "FATAL: archive size mismatch expected=$EXPECTED_ARCHIVE_BYTES actual=$actual_bytes" >&2
  mv "$archive" "$archive.bad"
  exit 1
fi
if ! printf '%s  %s\n' "$EXPECTED_ARCHIVE_SHA256" "$archive" | sha256sum --check --status; then
  echo "FATAL: archive SHA-256 mismatch" >&2
  mv "$archive" "$archive.bad"
  exit 1
fi
gzip -t "$archive"

# 3. Semantic check: 219 UPF v2 members, every one carrying the CC BY-SA 4.0 statement.
python3 -I - "$archive" "$EXPECTED_MEMBERS" <<'PY'
import re, sys, tarfile
path, expected = sys.argv[1], int(sys.argv[2])
name_re = re.compile(r"^[A-Z][a-z]?_ONCV_PBE(_FR)?-1\.[0-9]\.upf$")
phrase = "this work is licensed under the creative commons attribution-sharealike 4.0 international license"
count = 0
with tarfile.open(path, "r:gz") as tar:
    for member in tar.getmembers():
        if not member.isfile() or not name_re.match(member.name):
            raise SystemExit(f"FATAL: unexpected member {member.name!r}")
        text = tar.extractfile(member).read().decode("ascii")
        if '<UPF version="2.0.1">' not in text or "<PP_NONLOCAL>" not in text:
            raise SystemExit(f"FATAL: {member.name} is not a UPF v2 document with PP_NONLOCAL")
        if phrase not in " ".join(text.split()).lower():
            raise SystemExit(f"FATAL: {member.name} lacks the CC BY-SA 4.0 statement")
        count += 1
if count != expected:
    raise SystemExit(f"FATAL: expected {expected} UPF members, found {count}")
print(f"archive_members_ok={count} upf_v2=1 license_in_every_file=1")
PY

echo "archive_validation=ok bytes=$actual_bytes sha256=$EXPECTED_ARCHIVE_SHA256"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
