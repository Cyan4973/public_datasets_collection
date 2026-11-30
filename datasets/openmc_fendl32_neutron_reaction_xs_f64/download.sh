#!/usr/bin/env bash
# Download the OpenMC official FENDL-3.2 HDF5 library (single tar.xz) plus the
# pinned openmc.org data page that carries the CC-BY-4.0 notice.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openmc_fendl32_neutron_reaction_xs_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-openmc-fendl32/1.0"

ARCHIVE_URL="https://anl.box.com/shared/static/3cb7jetw7tmxaw6nvn77x6c578jnm2ey.xz"
EXPECTED_ARCHIVE_BYTES=335955104
# Not published upstream; pinned after the first full download (see README).
EXPECTED_ARCHIVE_SHA256="${EXPECTED_ARCHIVE_SHA256:-374d60526ff740ee2f6720524ad8dc3c76edb818bb257d1c72d8ed51c0739a2c}"
LICENSE_URL="https://raw.githubusercontent.com/openmc-dev/openmc.org/5639fc5b5d18fd045d398886a7b2ba84c2b1cb4e/data.md"
EXPECTED_LICENSE_SHA256="3f6b8b9950ad92e019ed0791575f563fb8eb5720d78dfd938719e47af5e9c099"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. License page (openmc.org data.md at a pinned commit).
license="$DOWNLOAD_DIR/openmc_org_data.md"
if [ ! -s "$license" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
    --max-time 120 --max-filesize 1000000 --user-agent "$UA" \
    --output "$license.part" "$LICENSE_URL"
  mv "$license.part" "$license"
fi
printf '%s  %s\n' "$EXPECTED_LICENSE_SHA256" "$license" | sha256sum --check --status || {
  echo "FATAL: license page sha256 mismatch" >&2; exit 1; }
grep -q '^license: CC-BY-4.0$' "$license" || { echo "FATAL: license page lacks CC-BY-4.0 frontmatter" >&2; exit 1; }
grep -q 'produced by the OpenMC development team' "$license" || { echo "FATAL: license page lacks producer statement" >&2; exit 1; }
grep -q '3cb7jetw7tmxaw6nvn77x6c578jnm2ey.xz' "$license" || { echo "FATAL: license page does not list the FENDL-3.2 archive" >&2; exit 1; }
echo "license_page=ok sha256=$EXPECTED_LICENSE_SHA256"

# 2. FENDL-3.2 archive (resumable; stall-based abort, no hard time limit).
archive="$DOWNLOAD_DIR/fendl32.tar.xz"
if [ -s "$archive" ] && [ "$(stat -c %s "$archive")" = "$EXPECTED_ARCHIVE_BYTES" ]; then
  echo "cache_hit path=$archive"
else
  echo "downloading url=$ARCHIVE_URL expected_bytes=$EXPECTED_ARCHIVE_BYTES"
  if [ -s "$archive.part" ] && [ "$(stat -c %s "$archive.part")" -gt "$EXPECTED_ARCHIVE_BYTES" ]; then
    rm -f "$archive.part"
  fi
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$archive.part" "$ARCHIVE_URL"
  actual="$(stat -c %s "$archive.part")"
  if [ "$actual" != "$EXPECTED_ARCHIVE_BYTES" ]; then
    echo "FATAL: archive size $actual != $EXPECTED_ARCHIVE_BYTES (partial kept for resume)" >&2
    exit 1
  fi
  mv "$archive.part" "$archive"
fi

actual_sha="$(sha256sum "$archive" | cut -d' ' -f1)"
echo "archive_sha256=$actual_sha"
if [ -n "$EXPECTED_ARCHIVE_SHA256" ] && [ "$actual_sha" != "$EXPECTED_ARCHIVE_SHA256" ]; then
  echo "FATAL: archive sha256 $actual_sha != pinned $EXPECTED_ARCHIVE_SHA256" >&2
  exit 1
fi
[ -n "$EXPECTED_ARCHIVE_SHA256" ] || echo "WARNING: archive sha256 not pinned yet; record $actual_sha in download.sh and manifest.toml"

# 3. Semantic validation: full xz stream integrity and tar structure.
if command -v xz >/dev/null 2>&1; then
  xz -t "$archive" && echo "xz_integrity=ok"
fi
python3 -I - "$archive" <<'PY'
import re
import sys
import tarfile

neutron = photon = 0
xml_neutron = None
with tarfile.open(sys.argv[1], mode="r|xz") as tf:
    for m in tf:
        if not m.name.startswith("fendl-3.2-hdf5"):
            raise SystemExit(f"FATAL: unexpected member {m.name!r}")
        if not m.isfile():
            continue
        if m.name == "fendl-3.2-hdf5/cross_sections.xml":
            text = tf.extractfile(m).read().decode("utf-8")
            xml_neutron = len(re.findall(r'type="neutron"', text))
        elif re.match(r"^fendl-3\.2-hdf5/neutron/[A-Za-z0-9_]+\.h5$", m.name):
            head = tf.extractfile(m).read(8)
            if head != b"\x89HDF\r\n\x1a\n":
                raise SystemExit(f"FATAL: {m.name} lacks the HDF5 signature")
            neutron += 1
        elif m.name.startswith("fendl-3.2-hdf5/photon/"):
            photon += 1
if xml_neutron != 192 or neutron != 192:
    raise SystemExit(f"FATAL: expected 192 neutron libraries, xml={xml_neutron} files={neutron}")
print(f"archive_structure=ok neutron_h5={neutron} photon_h5={photon} xml_neutron={xml_neutron}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
